# Tests

Write tests like a senior engineer.
New logic that can break without anyone seeing it (a branch, a loop, a parser, a data transformation, money, security, a contract between modules) gets one small test of its behavior and its real edge cases.
Nothing else gets a test: never layout or CSS values, wording, dependency lists, lint or tool configuration, wiring, or a case that repeats another.
One test file per unit, extended in place; never a new file per task or per fix.
A change to wording, a brief, a doc or a default needs no test.
A removed behavior takes its tests with it.

Run the tests of what you changed: `python3 -m tests.run <files>`.

The suite has a line budget (`BUDGET` in `tests/test_modules.py`): it is never raised to make room, tests are trimmed instead.
