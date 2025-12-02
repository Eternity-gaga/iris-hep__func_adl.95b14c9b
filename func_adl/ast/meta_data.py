import ast
from typing import Any, Dict, List, Optional, Tuple

from func_adl.ast.func_adl_ast_utils import FuncADLNodeTransformer
from func_adl.object_stream import ObjectStream


class _extract_metadata(FuncADLNodeTransformer):
    """Extract all the metadata from an expression, and remove the
    metadata nodes. Assume the metadata can all be bubbled to the top and
    has equal precedence.
    """

    def __init__(self):
        super().__init__()
        self._metadata = []

    @property
    def metadata(self) -> List[Dict[str, str]]:
        """Returns the metadata found while scanning expressions
        in the order it was encountered.

        Returns:
            List[Dict[str, str]]: List of all metadata found.
        """
        return self._metadata

    def visit_Call(self, node: ast.Call):
        """Detect a MetaData call, and remove it, storing the
        information.

        Args:
            node (ast.Call): The call node to process.

        Returns:
            ast.AST: The ast without the call node (if need be).
        """
        if isinstance(node.func, ast.Name) and node.func.id == "MetaData":
            self._metadata.append(ast.literal_eval(node.args[1]))
            return self.visit(node.args[0])
        return super().visit_Call(node)


def extract_metadata(a: ast.AST) -> Tuple[ast.AST, List[Dict[str, str]]]:
    """Returns the expresion with extracted metadata and the metadata, in order
    from the outter most to the inner most `MetaData` expressions.

    Args:
        a (ast.AST): The AST potentially containing metadata definitions

    Returns:
        Tuple[ast.AST, List[Dict[str, str]]]: a new AST without the metadata references
        and a list of metadata found.
    """
    e = _extract_metadata()
    a_new = e.visit(a)
    return a_new, e.metadata


def remove_empty_metadata(a: ast.AST) -> ast.AST:
    """Returns a new ast with any empty `MetaData` clauses removed.
    The old ast is not modified.

    Args:
        a (ast.AST): The AST of the query to clean up.

    Returns:
        ast.AST: The cleaned up AST.
    """

    class _cleaner(ast.NodeTransformer):

        def visit_Call(self, node: ast.Call):
            """TODO: Implement this function"""
            if isinstance(node.func, ast.Name) and node.func.id == "MetaData":
                # Check if MetaData call is empty (no arguments or empty arguments)
                if len(node.args) == 0 or (len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and node.args[0].value is None):
                    return None
            return node

    return _cleaner().visit(a)


def lookup_query_metadata(q: ObjectStream, metadata_name: str) -> Optional[Any]:
    """Walk back up the query tree to find metadata_name. Return `None` if not found.

    Args:
        q (ObjectStream): Object stream to walk back up.
        metadata_name (str): Name of the metadata item we are looking for

    Returns:
        Optional[Any]: Either the metadata value or `None`.
    """

    class _finder(ast.NodeVisitor):

        def __init__(self):
            """Initialize the finder with empty state"""
            self._metadata_name = None
            self._found_value = None

        @property
        def found(self) ->Optional[Any]:
            """Returns the found metadata value or None if not found"""
            return self._found_value

        def generic_visit(self, node: ast.AST):
            """Visit all nodes in the AST looking for metadata with our target name"""
            if isinstance(node, ast.Call):
                if (isinstance(node.func, ast.Name) 
                        and node.func.id == "MetaData" 
                        and len(node.args) == 2):
                    try:
                        metadata_dict = ast.literal_eval(node.args[1])
                        if isinstance(metadata_dict, dict):
                            if self._metadata_name in metadata_dict:
                                self._found_value = metadata_dict[self._metadata_name]
                    except (ValueError, SyntaxError):
                        pass
            super().generic_visit(node)

    ds_f = _finder()
    ds_f.visit(q.query_ast)

    return ds_f.found
