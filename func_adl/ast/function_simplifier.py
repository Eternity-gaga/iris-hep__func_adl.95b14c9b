# Various node visitors to clean up nested function calls of various types.
import ast
import copy
from typing import List, Optional, Tuple, Union, cast

from func_adl.ast.call_stack import argument_stack, stack_frame
from func_adl.ast.func_adl_ast_utils import (
    FuncADLNodeTransformer,
    is_call_of,
    unpack_Call,
)
from func_adl.util_ast import (
    function_call,
    lambda_body,
    lambda_body_replace,
    lambda_build,
    lambda_call,
    lambda_is_identity,
    lambda_is_true,
    lambda_unwrap,
)

argument_var_counter = 0


def arg_name():
    "Return a unique name that can be used as an argument"
    global argument_var_counter
    n = "arg_{0}".format(argument_var_counter)
    argument_var_counter += 1
    return n


def make_args_unique(a: ast.Lambda) -> ast.Lambda:
    """
    Replaces the lambda with a new lambda, with unique arguments names

    Args:
        a       Lambda function to be copied over

    Returns:
        l       New copy of the lambda. The original is unmodified.
    """

    class replace_args(ast.NodeTransformer):
        def __init__(self):
            ast.NodeTransformer.__init__(self)
            self._arg_stack: List[Tuple[str, str]] = []
            self._seen_lambda = False

        def visit_Lambda(self, node: ast.Lambda) -> ast.Lambda:
            if self._seen_lambda:
                mapping = [(a.arg, a.arg) for a in node.args.args]
            else:
                mapping = [(a.arg, arg_name()) for a in node.args.args]
                self._seen_lambda = True

            for old, new in mapping:
                self._arg_stack.append((old, new))

            r = self.generic_visit(node)
            assert isinstance(r, ast.Lambda)

            r.args.args = [ast.arg(arg=new, annotation=None) for old, new in mapping]
            for arg in node.args.args:
                self._arg_stack.pop()

            return r

        def visit_Name(self, node: ast.Name) -> ast.Name:
            for n in reversed(self._arg_stack):
                if n[0] == node.id:
                    return ast.Name(id=n[1])
            return node

    return replace_args().visit(copy.deepcopy(a))


def convolute(ast_g: ast.Lambda, ast_f: ast.Lambda):
    "Return an AST that represents g(f(args))"
    # Combine the lambdas into a single call by calling g with f as an argument
    l_g = make_args_unique(lambda_unwrap(ast_g))
    l_f = make_args_unique(lambda_unwrap(ast_f))

    x = arg_name()
    f_arg = ast.Name(x, ast.Load())
    call_g = ast.Call(l_g, [ast.Call(l_f, [f_arg], [])], [])

    call_g_lambda = lambda_build(x, call_g)

    # Build a new call to nest the functions
    return call_g_lambda


def make_Select(source: ast.AST, selection: ast.AST):
    "Make a select, and return source is selection is an identity"
    return (
        source if lambda_is_identity(selection) else function_call("Select", [source, selection])
    )


class FuncADLIndexError(Exception):
    """If we are doing an indexing operation and we are out of range, throw this."""

    def __init__(self, msg):
        Exception.__init__(self, msg)


def _is_method_call_on_first(node: ast.Call):
    """
    Determine if this is a call like First(seq).method(args).
    """
    if not isinstance(node.func, ast.Attribute):
        return False

    if not is_call_of(node.func.value, "First"):
        return False

    return True


class simplify_chained_calls(FuncADLNodeTransformer):
    """
    In order to cleanly evaluate things like tuples (which should not show up at the back end),
    we must move around various functions, evaluate others, etc., where we can. This AST
    transformer does that work.
    """

    def __init__(self):
        FuncADLNodeTransformer.__init__(self)

    def visit_Select_of_Select(self, parent: ast.Call, selection: ast.Lambda):
        """
        seq.Select(x: f(x)).Select(y: g(y))
        => Select(Select(seq, x: f(x)), y: g(y))
        is turned into
        seq.Select(x: g(f(x)))
        => Select(seq, x: g(f(x)))
        """
        _, parent_args = unpack_Call(parent)
        parent_source = parent_args[0]
        parent_selection = parent_args[1]
        return make_Select(parent_source, convolute(selection, parent_selection))

    def visit_Select_of_SelectMany(self, parent, selection):
        """
        seq.SelectMany(x: f(x)).Select(y: g(y))
        => Select(SelectMany(seq, x: f(x)), y: g(y))
        is turned into
        seq.SelectMany(x: f(x).Select(y: g(y)))
        => SelectMany(seq, x: Select(f(x), y: g(y)))
        """
        _, parent_args = unpack_Call(parent)
        parent_source = parent_args[0]
        parent_selection = parent_args[1]
        
        x = arg_name()
        f_arg = ast.Name(x, ast.Load())
        call_select = ast.Call(
            function_call("Select", [f_arg, selection]),
            [],
            []
        )
        new_selection = lambda_build(x, call_select)
        return function_call("SelectMany", [parent_source, convolute(new_selection, parent_selection)])

    def call_Select(self, node: ast.Call, args: List[ast.AST]):
        """
        Transformation #1:
        seq.Select(x: f(x)).Select(y: g(y))
        => Select(Select(seq, x: f(x)), y: g(y))
        is turned into
        seq.Select(x: g(f(x)))
        => Select(seq, x: g(f(x)))

        Transformation #2:
        seq.SelectMany(x: f(x)).Select(y: g(y))
        => Select(SelectMany(seq, x: f(x)), y: g(y))
        is turned into
        seq.SelectMany(x: f(x).Select(y: g(y)))
        => SelectMany(seq, x: Select(f(x), y: g(y)))

        Transformation #3:
        seq.Where(x: f(x)).Select(y: g(y))
        => Select(Where(seq, x: f(x), y: g(y))
        is not altered.
        """
        source = args[0]
        selection = args[1]
        
        if is_call_of(source, "Select"):
            return self.visit_Select_of_Select(cast(ast.Call, source), cast(ast.Lambda, selection))
        elif is_call_of(source, "SelectMany"):
            return self.visit_Select_of_SelectMany(cast(ast.Call, source), cast(ast.Lambda, selection))
        else:
            return node

    def visit_SelectMany_of_Select(self, parent_select: ast.Call, selection: ast.Lambda):
        """
        seq.Select(x: f(x)).SelectMany(y: g(y))
        => SelectMany(Select(seq, x: f(x)), y:g(y))
        is turned into
        seq.SelectMany(x: f(x).Select(y: g(y)))
        => SelectMany(seq, x: Select(f(x), y: g(y)))
        """
        _, parent_args = unpack_Call(parent_select)
        parent_source = parent_args[0]
        parent_selection = parent_args[1]
        
        x = arg_name()
        f_arg = ast.Name(x, ast.Load())
        call_select = ast.Call(
            function_call("Select", [f_arg, selection]),
            [],
            []
        )
        new_selection = lambda_build(x, call_select)
        return function_call("SelectMany", [parent_source, convolute(new_selection, parent_selection)])

    def visit_SelectMany_of_SelectMany(self, parent: ast.Call, selection: ast.Lambda):
        """
        Transformation #1:
        seq.SelectMany(x: f(x)).SelectMany(y: f(y))
        => SelectMany(SelectMany(seq, x: f(x)), y: f(y))
        is turned into:
        seq.SelectMany(x: f(x).SelectMany(y: f(y)))
        => SelectMany(seq, x: SelectMany(f(x), y: f(y)))
        """
        _, parent_args = unpack_Call(parent)
        parent_source = parent_args[0]
        parent_selection = parent_args[1]
        
        x = arg_name()
        f_arg = ast.Name(x, ast.Load())
        call_select = ast.Call(
            function_call("SelectMany", [f_arg, selection]),
            [],
            []
        )
        new_selection = lambda_build(x, call_select)
        return function_call("SelectMany", [parent_source, convolute(new_selection, parent_selection)])

    def call_SelectMany(self, node: ast.Call, args: List[ast.AST]):
        """
        Transformation #1:
        seq.SelectMany(x: f(x)).SelectMany(y: f(y))
        => SelectMany(SelectMany(seq, x: f(x)), y: f(y))
        is turned into:
        seq.SelectMany(x: f(x).SelectMany(y: f(y)))
        => SelectMany(seq, x: SelectMany(f(x), y: f(y)))

        Transformation #2:
        seq.Select(x: f(x)).SelectMany(y: g(y))
        => SelectMany(Select(seq, x: f(x)), y:g(y))
        is turned into
        seq.SelectMany(x: g(f(x)))
        => SelectMany(seq, x: g(f(x)))

        Transformation #3:
        seq.Where(x: f(x)).SelectMany(y: g(y))
        """
        source = args[0]
        selection = args[1]
        
        if is_call_of(source, "SelectMany"):
            return self.visit_SelectMany_of_SelectMany(cast(ast.Call, source), cast(ast.Lambda, selection))
        elif is_call_of(source, "Select"):
            return self.visit_SelectMany_of_Select(cast(ast.Call, source), cast(ast.Lambda, selection))
        else:
            return node

    def visit_Where_of_Where(self, parent: ast.Call, filter: ast.Lambda):
        """
        seq.Where(x: f(x)).Where(x: g(x))
        => Where(Where(seq, x: f(x)), y: g(y))
        is turned into
        seq.Where(x: f(x) and g(y))
        => Where(seq, x: f(x) and g(y))
        """
        _, parent_args = unpack_Call(parent)
        parent_source = parent_args[0]
        parent_filter = parent_args[1]
        
        x = arg_name()
        f_arg = ast.Name(x, ast.Load())
        combined_test = ast.BoolOp(
            op=ast.And(),
            values=[
                ast.Call(parent_filter, [f_arg], []),
                ast.Call(filter, [f_arg], [])
            ]
        )
        new_filter = lambda_build(x, combined_test)
        return function_call("Where", [parent_source, new_filter])

    def visit_Where_of_Select(self, parent, filter):
        """
        seq.Select(x: f(x)).Where(y: g(y))
        => Where(Select(seq, x: f(x)), y: g(y))
        Is turned into:
        seq.Where(x: g(f(x))).Select(x: f(x))
        => Select(Where(seq, x: g(f(x)), f(x))
        """
        _, parent_args = unpack_Call(parent)
        parent_source = parent_args[0]
        parent_selection = parent_args[1]
        
        new_filter = convolute(filter, parent_selection)
        return function_call("Select", [
            function_call("Where", [parent_source, new_filter]),
            parent_selection
        ])

    def visit_Where_of_SelectMany(self, parent, filter):
        """
        seq.SelectMany(x: f(x)).Where(y: g(y))
        => Where(SelectMany(seq, x: f(x)), y: g(y))
        Is turned into:
        seq.SelectMany(x: f(x).Where(y: g(y)))
        => SelectMany(seq, x: Where(f(x), g(y)))
        """
        _, parent_args = unpack_Call(parent)
        parent_source = parent_args[0]
        parent_selection = parent_args[1]
        
        x = arg_name()
        f_arg = ast.Name(x, ast.Load())
        call_where = ast.Call(
            function_call("Where", [f_arg, filter]),
            [],
            []
        )
        new_selection = lambda_build(x, call_where)
        return function_call("SelectMany", [parent_source, convolute(new_selection, parent_selection)])

    def call_Where(self, node: ast.Call, args: List[ast.AST]) -> ast.AST:
        """
        Transformation #1:
        seq.Where(x: f(x)).Where(x: g(x))
        => Where(Where(seq, x: f(x)), y: g(y))
        is turned into
        seq.Where(x: f(x) and g(y))
        => Where(seq, x: f(x) and g(y))

        Transformation #2:
        seq.Select(x: f(x)).Where(y: g(y))
        => Where(Select(seq, x: f(x)), y: g(y))
        Is turned into:
        seq.Where(x: g(f(x))).Select(x: f(x))
        => Select(Where(seq, x: g(f(x)), f(x))

        Transformation #3:
        seq.SelectMany(x: f(x)).Where(y: g(y))
        => Where(SelectMany(seq, x: f(x)), y: g(y))
        Is turned into:
        seq.SelectMany(x: f(x).Where(y: g(y)))
        => SelectMany(seq, x: Where(f(x), g(y)))
        """
        source = args[0]
        filter = args[1]
        
        if is_call_of(source, "Where"):
            return self.visit_Where_of_Where(cast(ast.Call, source), cast(ast.Lambda, filter))
        elif is_call_of(source, "Select"):
            return self.visit_Where_of_Select(cast(ast.Call, source), cast(ast.Lambda, filter))
        elif is_call_of(source, "SelectMany"):
            return self.visit_Where_of_SelectMany(cast(ast.Call, source), cast(ast.Lambda, filter))
        else:
            return node

    def select_method_call_on_first(self, node: ast.Call):
        """Turn
        First(seq).method(args)
        into
        First(Select(seq, s: s.method(args)))
        """
        assert isinstance(node.func, ast.Attribute)
        first_call = node.func.value
        _, first_args = unpack_Call(first_call)
        
        x = arg_name()
        attr = node.func.attr
        method_call = ast.Call(
            ast.Attribute(
                value=ast.Name(x, ast.Load()),
                attr=attr,
                ctx=ast.Load()
            ),
            node.args,
            []
        )
        select_lambda = lambda_build(x, method_call)
        return function_call("First", [
            function_call("Select", [first_args[0], select_lambda])
        ])

    def visit_Call(self, call_node):
        """We are looking for cases where an argument is another function or expression.
        In that case, we want to try to get an evaluation of the argument, and replace it in the
        AST of this function. This only works of the function we are calling is a lambda.

        Also, if this is a First() call, then move the call inside it.
        """
        if _is_method_call_on_first(call_node):
            return self.select_method_call_on_first(call_node)
            
        if is_call_of(call_node, "Select"):
            return self.call_Select(call_node, unpack_Call(call_node)[1])
        elif is_call_of(call_node, "SelectMany"):
            return self.call_SelectMany(call_node, unpack_Call(call_node)[1])
        elif is_call_of(call_node, "Where"):
            return self.call_Where(call_node, unpack_Call(call_node)[1])
        else:
            return call_node

    def visit_Subscript_Tuple(self, v: ast.Tuple, s: Union[ast.Num, ast.Constant, ast.Index]):
        """
        (t1, t2, t3...)[1] => t2

        Only works if index is a number
        """
        index = _get_value_from_index(s)
        if index is None or not isinstance(index, int):
            return ast.Subscript(value=v, slice=s, ctx=ast.Load())
        
        if index < 0 or index >= len(v.elts):
            raise FuncADLIndexError(f"Tuple index {index} is out of range")
        return v.elts[index]

    def visit_Subscript_List(self, v: ast.List, s: Union[ast.Num, ast.Constant, ast.Index]):
        """
        [t1, t2, t3...][1] => t2

        Only works if index is a number
        """
        index = _get_value_from_index(s)
        if index is None or not isinstance(index, int):
            return ast.Subscript(value=v, slice=s, ctx=ast.Load())
        
        if index < 0 or index >= len(v.elts):
            raise FuncADLIndexError(f"List index {index} is out of range")
        return v.elts[index]

    def visit_Subscript_Dict(self, v: ast.Dict, s: Union[ast.Num, ast.Constant, ast.Index]):
        """
        {t1, t2, t3...}[1] => t2
        """
        key = _get_value_from_index(s)
        if key is None:
            return ast.Subscript(value=v, slice=s, ctx=ast.Load())
        return self.visit_Subscript_Dict_with_value(v, key)

    def visit_Subscript_Dict_with_value(self, v: ast.Dict, s: Union[str, int]):
        """Do the lookup for the dict"""
        for i, k in enumerate(v.keys):
            if isinstance(k, ast.Constant) and k.value == s:
                return v.values[i]
            elif isinstance(k, ast.Num) and k.n == s:
                return v.values[i]
            elif isinstance(k, ast.Str) and k.s == s:
                return v.values[i]
        raise FuncADLIndexError(f"Dictionary key {s} not found")

    def visit_Subscript_Of_First(self, first: ast.AST, s):
        """
        Convert a seq.First()[0]
        ==>
        seq.Select(l: l[0]).First()

        Other work will do the conversion as needed.
        """
        x = arg_name()
        subscript = ast.Subscript(
            value=ast.Name(x, ast.Load()),
            slice=s,
            ctx=ast.Load()
        )
        select_lambda = lambda_build(x, subscript)
        return function_call("First", [
            function_call("Select", [first, select_lambda])
        ])

    def visit_Subscript(self, node):
        """
        Simple Reduction
        (t1, t2, t3...)[1] => t2

        Move [] past a First()
        seq.First()[0] => seq.Select(j: j[0]).First()
        """
        if is_call_of(node.value, "First"):
            first_call = cast(ast.Call, node.value)
            _, first_args = unpack_Call(first_call)
            return self.visit_Subscript_Of_First(first_args[0], node.slice)
        elif isinstance(node.value, ast.Tuple):
            return self.visit_Subscript_Tuple(node.value, node.slice)
        elif isinstance(node.value, ast.List):
            return self.visit_Subscript_List(node.value, node.slice)
        elif isinstance(node.value, ast.Dict):
            return self.visit_Subscript_Dict(node.value, node.slice)
        else:
            return node

    def visit_Name(self, name_node):
        """Do lookup and see if we should translate or not."""
        return name_node

    def visit_Attribute_Of_First(self, first: ast.AST, attr: str):
        """
        Convert a seq.First().attr
        ==>
        seq.Select(l: l.attr).First()

        Other work will do the conversion as needed.
        """
        x = arg_name()
        attr_node = ast.Attribute(
            value=ast.Name(x, ast.Load()),
            attr=attr,
            ctx=ast.Load()
        )
        select_lambda = lambda_build(x, attr_node)
        return function_call("First", [
            function_call("Select", [first, select_lambda])
        ])

    def visit_Attribute(self, node):
        """
        If this is a reference against a dict, then we can de-ref it if there is a key.
        Otherwise, we need to make sure to make a new version of the Attribute so it does
        not get reused'
        """
        if is_call_of(node.value, "First"):
            first_call = cast(ast.Call, node.value)
            _, first_args = unpack_Call(first_call)
            return self.visit_Attribute_Of_First(first_args[0], node.attr)
        else:
            return node


def _get_value_from_index(arg: Union[ast.Num, ast.Constant, ast.Index, ast.Str]) -> Optional[int]:
    """Deal with 3.7, and 3.8 differences in how indexing for list and tuple
    subscripts is handled.

    Args:
        arg (Union[ast.Num, ast.Constant, ast.Index]): Input ast to extract an index from.
                                                       Hopefully.
    """

    def extract(a: Union[ast.Num, ast.Constant]) -> Optional[int]:
        if isinstance(a, ast.Num):
            return cast(int, a.n)
        if isinstance(a, ast.Constant):
            return a.value
        if isinstance(a, ast.Str):
            return a.s
        return None

    if isinstance(arg, ast.Index):
        return extract(arg.value)  # type: ignore
    else:
        return extract(arg)
