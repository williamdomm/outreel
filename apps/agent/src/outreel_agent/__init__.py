"""Outreel Agent: find leads, qualify them, make a demo, draft the intro, track replies.

Implemented so far: the SQLite lead store with append-only state history
(`outreel_agent.store`) and CSV import (`outreel_agent.importer`), behind the
``outreel-agent leads`` command line. See apps/agent/README.md for the planned pipeline.
"""
