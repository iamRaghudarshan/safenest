"""The supplier's PUBLIC licence key, built into every copy of the program.

Public by design: it can check a signature and never make one, and it has
always shipped in every download (data/licence.json). It is built into the
program now because the copy used to take it from that file in the records
folder -- so whoever could write that folder (a shared or USB drive, another
account on the computer) could put in a key of their own, and the copy would
then accept their licences and install their "updates" (2 January 2027).

runner.py uses it in a packaged copy, and a key beside the records is then
ignored. Empty would mean a build made for no supplier, which then falls back
to the key beside the records, as every copy before 3.52 did.
"""

PUBLIC_KEY_HEX = "42b5a5d1621675209d1e738e99f91f979c6dc026c428fe711259c0585b867409"
