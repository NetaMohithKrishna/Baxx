import ast
import operator
import re


_ALLOWED_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


class CalculatorError(Exception):
    """Raised when a mathematical expression is invalid."""


def calculate(expression: str):
    if not isinstance(expression, str):
        raise CalculatorError("Expression must be a string.")

    expression = expression.strip()

    if not expression:
        raise CalculatorError("Expression is empty.")

    # Hard limit prevents absurdly large inputs.
    if len(expression) > 200:
        raise CalculatorError("Expression is too long.")

    try:
        tree = ast.parse(
            expression,
            mode="eval",
        )
    except SyntaxError as exc:
        raise CalculatorError(
            f"Invalid expression: {exc.msg}"
        ) from exc

    try:
        return _evaluate(tree.body)
    except ZeroDivisionError as exc:
        raise CalculatorError(
            "Division by zero."
        ) from exc


def _evaluate(node):

    if isinstance(node, ast.Constant):

        if isinstance(node.value, bool):
            raise CalculatorError(
                "Boolean values are not allowed."
            )

        if isinstance(
            node.value,
            (int, float),
        ):
            return node.value

        raise CalculatorError(
            "Only numeric values are allowed."
        )

    if isinstance(node, ast.BinOp):

        operation = _ALLOWED_OPERATORS.get(
            type(node.op)
        )

        if operation is None:
            raise CalculatorError(
                "Unsupported operator."
            )

        left = _evaluate(node.left)
        right = _evaluate(node.right)

        # Prevent absurd exponentiation.
        if isinstance(node.op, ast.Pow):
            if abs(right) > 100:
                raise CalculatorError(
                    "Exponent is too large."
                )

        return operation(
            left,
            right,
        )

    if isinstance(node, ast.UnaryOp):

        operation = _ALLOWED_OPERATORS.get(
            type(node.op)
        )

        if operation is None:
            raise CalculatorError(
                "Unsupported unary operator."
            )

        return operation(
            _evaluate(node.operand)
        )

    raise CalculatorError(
        "Invalid mathematical expression."
    )


def format_result(value):

    if isinstance(value, float):

        if value.is_integer():
            return str(int(value))

        return f"{value:.12g}"

    return str(value)


_EXPR_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:\(*\s*\d+(?:\.\d+)?\s*\)*)(?:\s*(?:[+\-*/^%])\s*(?:\(*\s*\d+(?:\.\d+)?\s*\)*))+"
)


def precompute_prompt_expressions(text: str, *, max_items: int = 4) -> list[str]:
    """Deterministically evaluate arithmetic sub-expressions in a prompt using IEEE-754 float64.

    Prevents small local models from guessing wrong float32 or multi-step math in prose.
    """
    raw = str(text or "")
    if not raw or not re.search(r"[+\-*/^%]", raw):
        return []
    # Skip simple ISO dates like 2026-12-19
    cleaned = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b", " ", raw)
    seen: set[str] = set()
    out: list[str] = []
    for m in _EXPR_CANDIDATE_RE.finditer(cleaned):
        expr = re.sub(r"\s+", " ", m.group(0)).strip(" ,.;:!?")
        if not expr or expr in seen:
            continue
        # Skip single-hyphen ranges without spaces if they look like words/dates (e.g. "1-3") only when tiny
        if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2,4}", expr):
            continue
        seen.add(expr)
        norm_expr = expr.replace("^", "**")
        try:
            val = calculate(norm_expr)
            if isinstance(val, float) and not val.is_integer():
                exact_str = repr(val)
                rounded_str = f"{val:.12g}"
                if exact_str != rounded_str:
                    out.append(f"{expr} = {exact_str} (exact IEEE-754 float64; rounded: {rounded_str})")
                else:
                    out.append(f"{expr} = {rounded_str}")
            else:
                out.append(f"{expr} = {format_result(val)}")
        except CalculatorError as exc:
            out.append(f"{expr} -> Error: {exc}")
        if len(out) >= max_items:
            break
    return out


def test_calculator():

    tests = [
        ("24/4", "6"),
        ("25*37", "925"),
        ("100-25", "75"),
        ("10+5", "15"),
        ("2^3", None),
        ("(10+5)*2", "30"),
        ("10/4", "2.5"),
        ("10%3", "1"),
        ("1/0", None),
        ("hello", None),
    ]

    print("===== CALCULATOR TEST =====")

    for expression, expected in tests:

        try:
            # Python's AST uses ** for exponentiation.
            normalized = expression.replace(
                "^",
                "**",
            )

            result = format_result(
                calculate(normalized)
            )

            print(
                f"{expression:15} -> {result}"
            )

            if expected is not None:
                assert result == expected

        except CalculatorError as exc:

            print(
                f"{expression:15} -> ERROR: {exc}"
            )


if __name__ == "__main__":
    test_calculator()
