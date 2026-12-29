"""Run the side-effect-free part of a notebook entry point with the real argparse.

Only the operations below are interpreted. No submitted Python or imports are
executed. Stop at the first file access or unsupported operation, on the path
actually taken. An inconclusive probe is advisory (Colab has its own packages).
"""
import argparse
import ast
import operator
import sys
from pathlib import PurePosixPath


class Boundary(Exception):
    pass


class Returned(Exception):
    """A return leaves the current function, including nested if blocks."""


class StartupError(Exception):
    pass


def simulate(source, filename, argv):
    tree = ast.parse(source, filename)
    modules = {'argparse': {'ArgumentParser': argparse.ArgumentParser},
               'pathlib': {'Path': PurePosixPath}, 'sys': {'argv': argv, 'exit': sys.exit}}
    scope = {'__name__': '__main__', '__file__': filename, '__doc__': ast.get_docstring(tree),
             'int': int, 'float': float, 'str': str, 'print': print, 'len': len,
             'SystemExit': SystemExit, 'RuntimeError': RuntimeError, 'ValueError': ValueError}

    opaque = object()
    parsed = False

    def value(node, env):
        nonlocal parsed
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in env and env[node.id] is not opaque:
            return env[node.id]
        if isinstance(node, (ast.Tuple, ast.List)):
            return [value(e, env) for e in node.elts]
        if isinstance(node, ast.Attribute):
            obj = value(node.value, env)
            if isinstance(obj, dict) and node.attr in obj:
                return obj[node.attr]
            if isinstance(obj, argparse.Namespace) and node.attr in vars(obj):
                return vars(obj)[node.attr]
            if isinstance(obj, argparse.ArgumentParser) and node.attr in ('add_argument', 'parse_args', 'parse_known_args'):
                return getattr(obj, node.attr)
        if isinstance(node, ast.Subscript):
            obj = value(node.value, env)
            if isinstance(obj, (list, tuple, str)):
                if isinstance(node.slice, ast.Slice):
                    bounds = [value(v, env) if v else None for v in (node.slice.lower, node.slice.upper, node.slice.step)]
                    return obj[slice(*bounds)]
                return obj[value(node.slice, env)]
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            compare = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Gt: operator.gt, ast.Lt: operator.lt,
                       ast.GtE: operator.ge, ast.LtE: operator.le}.get(type(node.ops[0]))
            if compare:
                return compare(value(node.left, env), value(node.comparators[0], env))
        if isinstance(node, ast.Call):
            fn = value(node.func, env)
            args = [value(a, env) for a in node.args]
            kwargs = {k.arg: value(k.value, env) for k in node.keywords}
            if isinstance(fn, ast.FunctionDef) and not args and not kwargs:
                try:
                    return statements(fn.body, {**scope, **defaults(fn, env)})
                except Returned as ret:
                    return ret.args[0]
            if fn is argparse.ArgumentParser and not args and set(kwargs) <= {'description', 'prog', 'allow_abbrev', 'add_help'}:
                return fn(**kwargs)
            if fn is len and len(args) == 1 and isinstance(args[0], (list, str, tuple)):
                return len(args[0])
            if fn in (SystemExit, RuntimeError, ValueError) and not kwargs:
                return fn(*args)
            if fn is sys.exit:
                sys.exit(*args)
            if fn is print:
                return None
            if fn in (PurePosixPath, str, int, float) and all(isinstance(x, (str, float, int)) for x in args) and not kwargs:
                return fn(*args)
            if isinstance(getattr(fn, '__self__', None), argparse.ArgumentParser):
                if fn.__name__ == 'add_argument' and set(kwargs) <= {
                        'type', 'required', 'default', 'action', 'nargs', 'const', 'choices', 'help', 'dest', 'metavar'}:
                    if kwargs.get('type') not in (None, int, float, str, PurePosixPath):
                        raise Boundary(node.lineno)
                    return fn(*args, **kwargs)
                if fn.__name__ in ('parse_args', 'parse_known_args') and len(args) <= 1 and not kwargs:
                    result = fn(argv[1:] if not args or args[0] is None else args[0])
                    parsed = True
                    return result
        raise Boundary(node.lineno)

    def defaults(fn, env):
        a = fn.args
        if (a.posonlyargs or a.vararg or a.kwarg or a.kwonlyargs or len(a.args) != len(a.defaults)
                or fn.decorator_list):
            raise Boundary(fn.lineno)
        return {key.arg: value(v, env) for key, v in zip(a.args, a.defaults)}

    def assign(target, result, env):
        if isinstance(target, ast.Name):
            env[target.id] = result
        elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(result, (tuple, list)) and len(target.elts) == len(result):
            for key, val in zip(target.elts, result):
                assign(key, val, env)
        else:
            raise Boundary(target.lineno)

    def statements(nodes, env):
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    name = alias.asname or alias.name
                    group = modules.get(getattr(node, 'module', None), {})
                    # A cloud-only module is opaque until used.
                    env[name] = modules.get(alias.name, opaque) if isinstance(node, ast.Import) else group.get(alias.name, opaque)
            elif isinstance(node, ast.FunctionDef) and not node.decorator_list:
                env[node.name] = node
            elif isinstance(node, ast.If):
                statements(node.body if value(node.test, env) else node.orelse, env)
            elif isinstance(node, ast.Expr):
                value(node.value, env)
            elif isinstance(node, ast.Assign):
                result = value(node.value, env)
                for target in node.targets:
                    assign(target, result, env)
            elif isinstance(node, ast.Assert):
                if not value(node.test, env):
                    raise StartupError(value(node.msg, env) if node.msg else 'assertion failed')
            elif isinstance(node, ast.Raise) and node.exc:
                exc = value(node.exc, env)
                if isinstance(exc, SystemExit):
                    raise exc
                if isinstance(exc, (RuntimeError, ValueError)):
                    raise StartupError(str(exc))
                raise Boundary(node.lineno)
            elif isinstance(node, ast.Return):
                raise Returned(value(node.value, env) if node.value else None)
            elif not isinstance(node, ast.Pass):
                raise Boundary(node.lineno)

    try:
        statements(tree.body, scope)
    except Boundary as stop:
        print(f'啟動預檢於第 {stop} 行停止，之後嘅程式未核實', file=sys.stderr)
        if parsed:
            return
        # A self-contained job often stages modules or imports GPU libraries before
        # constructing its parser. Replay its actual option declarations separately.
        # Conditional declarations and dynamic flags are inconclusive, never grounds
        # for rejecting the job. This pass checks option spelling, not defaults.
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                statements([node], scope)
        for parent in ast.walk(tree):
            body = getattr(parent, 'body', None)
            if not isinstance(body, list):
                continue
            parsers = {}
            for stmt in body:
                call = getattr(stmt, 'value', None)
                if not isinstance(call, ast.Call):
                    continue
                if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                        and ast.unparse(call.func) in ('argparse.ArgumentParser', 'ArgumentParser')):
                    try:
                        parsers[stmt.targets[0].id] = value(call, scope)
                    except Boundary:
                        pass
                if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
                    continue
                key = call.func.value.id
                if key not in parsers:
                    continue
                env = {**scope, key: parsers[key]}
                try:
                    if call.func.attr == 'add_argument':
                        call.keywords = [k for k in call.keywords if k.arg != 'default']
                        value(call, env)
                    elif call.func.attr in ('parse_args', 'parse_known_args') and not call.args and not call.keywords:
                        value(call, env)
                        print(f'第 {call.lineno} 行選項獨立預演接受 -f；前置程式同預設值未核實', file=sys.stderr)
                except SystemExit:
                    print(f'第 {call.lineno} 行選項獨立預演拒絕 -f；請核對實際入口', file=sys.stderr)
                except (Boundary, TypeError, ValueError, argparse.ArgumentError):
                    del parsers[key]



if __name__ == '__main__':
    try:
        simulate(sys.stdin.read(), sys.argv[1], sys.argv[1:])
    except StartupError as exc:
        sys.exit(f'啟動時出錯：{str(exc)[:300]}')
    except SyntaxError as exc:
        # A newer cloud Python may support syntax missing locally (match, type statements, ...).
        if exc.msg in ('unterminated string literal', 'unexpected EOF while parsing') or 'was never closed' in exc.msg:
            sys.exit(f'啟動語法錯誤（第 {exc.lineno} 行）：{exc.msg}')
        print(f'本機 Python 未能解析第 {exc.lineno} 行：{exc.msg}', file=sys.stderr)
    except (RecursionError, TypeError, ValueError, IndexError, argparse.ArgumentError) as exc:
        print(f'啟動預檢未能模擬：{type(exc).__name__}', file=sys.stderr)
