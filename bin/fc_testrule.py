"""The one rule every agent that writes a test is given."""

TEST_RULE = ("Write tests like a senior engineer. "
             "New logic that can break without anyone seeing it (a branch, a loop, a parser, a data transformation, money, security, a contract between modules) gets one small test of its behavior and its real edge cases. "
             "Nothing else gets a test: never layout or CSS values, wording, dependency lists, lint or tool configuration, wiring, or a case that repeats another. "
             "One test file per unit, extended in place; never a new file per task or per fix.")
