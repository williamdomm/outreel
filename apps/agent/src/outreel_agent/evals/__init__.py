"""Prompt evaluation: invented cases, checks in code and one command that runs them.

``cases.json`` holds the inputs for the tasks ``video_script``, ``lead_score``,
``outreach_message`` and ``reply_triage``. `cases` sends each one through the same function
the product uses and judges the answer with `checks`; `runner` counts passes, cost and time.
Running it calls real models, so ``outreel-agent eval`` asks for ``--yes``.
"""
