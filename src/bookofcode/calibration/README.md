# Calibration set

Six small, known cases: two under-engineered, two over-engineered, two best-engineered. The file name starts with the grade it should get. Run `python scripts/calibrate.py --provider claude-cli` to see how a model and the current prompt do. A prompt change that lowers the score is a regression. Target: at least 5 of 6, and BEST is never given to the first four.
