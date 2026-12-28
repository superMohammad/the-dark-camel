"""Example plugin: adds a tiny calculator tool. Copy and edit this file to
drop in your own tools without touching the harness. The harness scans
`plugins/` for python files and calls each file's `register(registry)`."""
from qwen_harness.registry import Registry, Tool


def _calculate(expression: str) -> str:
    import ast
    import operator

    allowed_ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.Pow: operator.pow,
        ast.USub: operator.neg,
        ast.UAdd: operator.pos,
        ast.Mod: operator.mod,
        ast.FloorDiv: operator.floordiv,
    }

    def evaluate(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in allowed_ops:
            return allowed_ops[type(node.op)](evaluate(node.left), evaluate(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in allowed_ops:
            return allowed_ops[type(node.op)](evaluate(node.operand))
        raise ValueError(f"unsupported expression node: {type(node).__name__}")

    tree = ast.parse(expression, mode="eval")
    return str(evaluate(tree))


def register(registry: Registry) -> None:
    registry.add_tool(
        Tool(
            name="calculator",
            description="Evaluate a basic arithmetic expression (+ - * / ** % //). No variables, no calls.",
            parameters={
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
            run=_calculate,
        )
    )
