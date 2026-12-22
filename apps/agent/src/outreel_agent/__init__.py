"""Outreel Agent: find leads, qualify them, make a demo, draft the intro, track replies.

Implemented so far, behind the ``outreel-agent`` command line: the SQLite lead store with
append-only state history (`outreel_agent.store`), CSV import (`outreel_agent.importer`),
website enrichment (`outreel_agent.enrich`), the lead rules (`outreel_agent.qualify`),
scoring (`outreel_agent.score`), sample videos (`outreel_agent.demo`) and intro drafts with a
review queue (`outreel_agent.drafts`). Nothing is sent yet. See
apps/agent/README.md for the planned pipeline.
"""
