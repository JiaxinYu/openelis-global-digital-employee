"""AI guardrails for the Digital Employee: topic limit + prompt-injection handling (rules + local classifier) + strike / suspension.

Everything here is local and deterministic: no external call, no randomness.  Entry points:
  engine.GuardEngine.evaluate()        -> Verdict   (called by the orchestrator BEFORE the LLM)
  untrusted.sanitize_untrusted()       -> tool / DB / page text is checked + wrapped before it reaches the LLM
  store.GuardStore                     -> strikes, suspensions, append-only hash-chained events, admin alerts
"""
