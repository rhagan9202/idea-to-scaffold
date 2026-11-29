"""Run ${name}: `python -m ${module}` (commands.entry). The held-out tests drive the program through it."""
import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print(f"unknown command: {args[0]}", file=sys.stderr)
        return 2
    print("${name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
