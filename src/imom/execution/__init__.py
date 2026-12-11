"""Execution: how an order becomes a fill. Model a reads bars; model b will read quotes."""

from .bar_fill import MODEL_NAME, BarFillModel, Fill, RestingOutcome, triggers

__all__ = ["MODEL_NAME", "BarFillModel", "Fill", "RestingOutcome", "triggers"]
