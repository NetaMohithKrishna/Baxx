import sympy as sp


def evaluate(expression):

    try:
        expression = expression.replace("^", "**")

        result = sp.sympify(expression)

        return str(sp.simplify(result))

    except Exception as e:
        return f"Calculation error: {e}"
