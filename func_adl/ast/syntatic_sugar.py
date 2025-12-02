import ast
import sys
from typing import Any, List

from func_adl.util_ast import lambda_build

if sys.version_info >= (3, 9):

    def unparse_ast(a: ast.AST) -> str:
        return ast.unparse(a)

else:  # pragma: no cover

    def unparse_ast(a: ast.AST) -> str:
        return ast.dump(a)


def resolve_syntatic_sugar(a: ast.AST) ->ast.AST:
    """Transforms python idioms into func_adl statements where it makes sense

    * List comprehensions are turned into `Select` statements
    * Generator expressions are turned into `Select` statements

    Args:
        a (ast.AST): The AST to scan for syntatic sugar

    Returns:
        ast.AST: The resolved syntax
    """
    class ResolveSugar(ast.NodeTransformer):
        def visit_ListComp(self, node: ast.ListComp) -> ast.Call:
            # Convert list comprehension to Select call
            return self._convert_comp_to_select(node)

        def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.Call:
            # Convert generator expression to Select call
            return self._convert_comp_to_select(node)

        def _convert_comp_to_select(self, node: ast.ListComp | ast.GeneratorExp) -> ast.Call:
            # The target is the expression being evaluated
            target = node.elt if isinstance(node, ast.ListComp) else node.generators[0].iter
            
            # The lambda argument is the iteration variable
            lambda_arg = node.generators[0].target
            
            # Build the lambda expression
            lambda_expr = ast.Lambda(
                args=ast.arguments(
                    posonlyargs=[],
                    args=[ast.arg(arg=lambda_arg.id, annotation=None)],
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=[]
                ),
                body=node.elt
            )
            
            # Create the Select call
            return lambda_build('Select', node.generators[0].iter, lambda_expr)

    return ResolveSugar().visit(a)
