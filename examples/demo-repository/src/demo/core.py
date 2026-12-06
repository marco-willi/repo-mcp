"""Demo module."""


def greet(name: str) -> str:
    return f"Hello, {name}!"


class Counter:
    def __init__(self) -> None:
        self.total = 0

    def add(self, n: int) -> int:
        self.total += n
        return self.total
