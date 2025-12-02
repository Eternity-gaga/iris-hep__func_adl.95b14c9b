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


def resolve_syntatic_sugar(a: ast.AST) -> ast.AST:
    """Transforms python idioms into func_adl statements where it makes sense

    * List comprehensions are turned into `Select` statements
    * Generator expressions are turned into `Select` statements

    Args:
        a (ast.AST): The AST to scan for syntatic sugar

    Returns:
        ast.AST: The resolved syntax
    """

    class syntax_transformer(ast.NodeTransformer):

        def resolve_generator(self, lambda_body: ast.AST, generators: List[ast.
            comprehension], node: ast.AST) ->ast.AST:
            """Translate a list comprehension or a generator to Select statements.

            `[j.pt() for j in jets] -> jets.Select(lambda j: j.pt())`

            Args:
                lambda_body (ast.AST): The target of the lambda expression
                generators (List[ast.comprehension]): The list of generators
                node (ast.AST): The original AST node

            Returns:
                ast.AST: The reformed ast (untouched if no expression detected)
            """
            if len(generators) != 1:
                return node  # Only handle simple cases with one generator
        
            gen = generators[0]
            if gen.ifs:
                return node  # Don't handle if clauses for now
            
            # Create the lambda expression
            lambda_expr = lambda_build([ast.arg(arg=gen.target.id, annotation=None)], lambda_body)
        
            # Create the Select call
            select_call = ast.Call(
                func=ast.Attribute(
                    value=gen.iter,
                    attr='Select',
                    ctx=ast.Load()
                ),
                args=[lambda_expr],
                keywords=[]
            )
        
            return select_call

        def visit_ListComp(self, node: ast.ListComp) ->Any:
            """Translate a list comprehension into a Select statement"""
            transformed = self.resolve_generator(node.elt, node.generators, node)
            if transformed is not node:
                return transformed
            return self.generic_visit(node)

        def visit_GeneratorExp(self, node: ast.GeneratorExp) ->Any:
            """Translate a generator into a Select statement"""
            transformed = self.resolve_generator(node.elt, node.generators, node)
            if transformed is not node:
                return transformed
            return self.generic_visit(node)

    return syntax_transformer().visit(a)
