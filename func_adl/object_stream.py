from __future__ import annotations

import ast
import copy
import logging
from typing import (
    Any,
    Awaitable,
    Callable,
    Dict,
    Generic,
    Iterable,
    List,
    Optional,
    Type,
    TypeVar,
    Union,
    cast,
)

from make_it_sync import make_sync

from func_adl.util_types import unwrap_iterable

from .util_ast import as_ast, check_ast, function_call, parse_as_ast

# Attribute that will be used to store the executor reference
executor_attr_name = "_func_adl_executor"

T = TypeVar("T")
S = TypeVar("S")


class ReturnedDataPlaceHolder:
    """Type returned for awkward, etc.,"""

    pass


def _local_simplification(a: ast.Lambda) -> ast.Lambda:
    """Simplify the AST by removing unnecessary statements and
    syntatic sugar
    """
    from func_adl.ast.syntatic_sugar import resolve_syntatic_sugar

    r = resolve_syntatic_sugar(a)
    assert isinstance(r, ast.Lambda), "resolve_syntatic_sugar must return a lambda"
    return r


class ObjectStream(Generic[T]):
    """
    The objects can be events, jets, electrons, or just floats, or arrays of floats.

    `ObjectStream` holds onto the AST that will produce this stream of objects. The chain
    of `ObjectStream` objects, linked together, is a DAG that stores the user's intent.

    Every stream has an _object type_. This is the type of the elements of the stream. For example,
    the top stream, the objects are of type `Event` (or `xADOEvent`). If you transform an `Event`
    into a list of jets, then the object type will be a list of `Jet` objects. Each element of the
    stream is an array. You can also lift this second array of `Jets` and turn it into a plain
    stream of `Jets` using the `SelectMany` method below. In that case, you'll no longer be able
    to tell the boundary between events.

    `TypeVar` T is the item type (so this represents, if one were to think of this as loop-a-ble,
    `Iterable[T]`).
    """

    def __init__(self, the_ast: ast.AST, item_type: Type=Any):
        """
        Initialize the stream with the ast that will produce this stream of objects.
        The user will almost never use this initializer.
        """
        self._q_ast = the_ast
        self._item_type = item_type
        self._metadata: Dict[str, Any] = {}
        self._q_metadata: Dict[str, Any] = {}

    @property
    def item_type(self) -> Type:
        """Returns the type of the item this is a stream of. None if not known."""
        return self._item_type

    @property
    def query_ast(self) -> ast.AST:
        """Return the query `ast` that this `ObjectStream` represents

        Returns:
            ast.AST: The python `ast` that is represented by this query
        """
        return self._q_ast

    def clone_with_new_ast(self, new_ast: ast.AST, new_type: type[S]
        ) -> ObjectStream[S]:
        new_stream = ObjectStream(new_ast, new_type)
        new_stream._metadata = copy.deepcopy(self._metadata)
        new_stream._q_metadata = copy.deepcopy(self._q_metadata)
        return new_stream

    def SelectMany(self, func: Union[str, ast.Lambda, Callable[[T],
        Iterable[S]]]) -> ObjectStream[S]:
        func_ast = parse_as_ast(func)
        func_ast = _local_simplification(func_ast)
        new_ast = function_call('SelectMany', [self._q_ast, func_ast])
        return_type = unwrap_iterable(self._item_type)
        return self.clone_with_new_ast(new_ast, return_type)

    def Select(self, f: Union[str, ast.Lambda, Callable[[T], S]]
        ) -> ObjectStream[S]:
        func_ast = parse_as_ast(f)
        func_ast = _local_simplification(func_ast)
        new_ast = function_call('Select', [self._q_ast, func_ast])
        return self.clone_with_new_ast(new_ast, Any)

    def Where(self, filter: Union[str, ast.Lambda, Callable[[T], bool]]
        ) -> ObjectStream[T]:
        func_ast = parse_as_ast(filter)
        func_ast = _local_simplification(func_ast)
        new_ast = function_call('Where', [self._q_ast, func_ast])
        return self.clone_with_new_ast(new_ast, self._item_type)

    def MetaData(self, metadata: Dict[str, Any]) -> ObjectStream[T]:
        new_stream = self.clone_with_new_ast(self._q_ast, self._item_type)
        for k, v in metadata.items():
            if k in new_stream._metadata:
                logging.warning(f"Overwriting metadata key {k}")
            new_stream._metadata[k] = v
        return new_stream

    def QMetaData(self, metadata: Dict[str, Any]) -> ObjectStream[T]:
        new_stream = self.clone_with_new_ast(self._q_ast, self._item_type)
        for k, v in metadata.items():
            if k in new_stream._q_metadata:
                logging.warning(f"Overwriting query metadata key {k}")
            new_stream._q_metadata[k] = v
        return new_stream

    def AsPandasDF(self, columns: Union[str, List[str]]=[]) -> ObjectStream[
        ReturnedDataPlaceHolder]:
        columns_list = [columns] if isinstance(columns, str) else columns
        new_ast = function_call('AsPandasDF', [self._q_ast, as_ast(columns_list)])
        return self.clone_with_new_ast(new_ast, ReturnedDataPlaceHolder)
    as_pandas = AsPandasDF

    def AsROOTTTree(self, filename: str, treename: str, columns: Union[str,
        List[str]]=[]) -> ObjectStream[ReturnedDataPlaceHolder]:
        columns_list = [columns] if isinstance(columns, str) else columns
        new_ast = function_call('AsROOTTTree', [
            self._q_ast, 
            as_ast(filename), 
            as_ast(treename), 
            as_ast(columns_list)
        ])
        return self.clone_with_new_ast(new_ast, ReturnedDataPlaceHolder)
    as_ROOT_tree = AsROOTTTree

    def AsParquetFiles(self, filename: str, columns: Union[str, List[str]]=[]
        ) -> ObjectStream[ReturnedDataPlaceHolder]:
        columns_list = [columns] if isinstance(columns, str) else columns
        new_ast = function_call('AsParquetFiles', [
            self._q_ast, 
            as_ast(filename), 
            as_ast(columns_list)
        ])
        return self.clone_with_new_ast(new_ast, ReturnedDataPlaceHolder)
    as_parquet = AsParquetFiles

    def AsAwkwardArray(self, columns: Union[str, List[str]]=[]) -> ObjectStream[
        ReturnedDataPlaceHolder]:
        columns_list = [columns] if isinstance(columns, str) else columns
        new_ast = function_call('AsAwkwardArray', [
            self._q_ast, 
            as_ast(columns_list)
        ])
        return self.clone_with_new_ast(new_ast, ReturnedDataPlaceHolder)
    as_awkward = AsAwkwardArray

    def _get_executor(self, executor: Optional[Callable[[ast.AST, Optional[
        str]], Awaitable[Any]]]=None) -> Callable[[ast.AST, Optional[str]],
        Awaitable[Any]]:
        if executor is not None:
            return executor
        
        if hasattr(self, executor_attr_name):
            return getattr(self, executor_attr_name)
        
        raise ValueError("No executor has been defined for this ObjectStream")
