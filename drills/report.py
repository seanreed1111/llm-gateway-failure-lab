"""What a drill prints, and the numbers it promises to get right."""


class Report:
    def __init__(self) -> None:
        self.checked = 0
        self.wrong: list[str] = []

    def show(self, title: str, before: str, after: str) -> None:
        print(f"\n{title}\n  before: {before}\n  after:  {after}")

    def note(self, text: str) -> None:
        print(f"  {text}")

    def equal(self, what: str, got: object, wanted: object) -> None:
        self.count(what, f"got {got}, wanted {wanted}", is_right=got == wanted)

    def holds(self, what: str, *, is_so: bool) -> None:
        self.count(what, "it isn't so", is_right=is_so)

    def between(self, what: str, got: float, at_least: float, at_most: float) -> None:
        self.count(
            what, f"got {got:g}, wanted {at_least:g} to {at_most:g}", is_right=at_least <= got <= at_most
        )

    def count(self, what: str, detail: str, *, is_right: bool) -> None:
        self.checked += 1
        if not is_right:
            self.wrong.append(f"{what}: {detail}")
            print(f"  WRONG  {what}: {detail}")

    def exit_code(self) -> int:
        """0 only when something was checked and all of it was right."""
        if self.checked and not self.wrong:
            print(f"\nAll {self.checked} checks passed.")
            return 0
        print(f"\nFAILED: {len(self.wrong)} of {self.checked} checks were wrong.")
        return 1
