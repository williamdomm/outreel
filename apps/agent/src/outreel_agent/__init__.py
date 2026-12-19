"""Outreel Agent: find leads, qualify them, make a demo, draft the intro, track replies.

Implemented so far: the SQLite lead store with append-only state history
(`outreel_agent.store`), CSV import (`outreel_agent.importer`) and intro drafts with a review
queue (`outreel_agent.drafts`), behind the ``outreel-agent`` command line. Nothing is sent
yet. See apps/agent/README.md for the planned pipeline.
"""
