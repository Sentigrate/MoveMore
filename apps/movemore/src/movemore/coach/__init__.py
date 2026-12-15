"""MoveMore Coach: deterministic facts from sensor, activities and diary; an LLM tells the story.

Every number the coach may quote comes from ``facts.py`` (pure Python over the ``Workspace``). The
language model only turns that fact sheet into a short review and tags diary notes; it never sees
raw sensor data and never computes. Design notes: Heydari et al., Nature 2026 ("The anatomy of a
personal health agent") — plan-first data sufficiency, staged coaching, persistent memory.
"""
