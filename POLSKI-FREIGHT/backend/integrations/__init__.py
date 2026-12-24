"""Adapters to outside systems.

Every simulated adapter returns references starting with "SIM-" and sets
`simulated=True`, so nothing it produces can pass for an official acceptance.
A live adapter implements the same protocol and is selected in `registry`.
"""
