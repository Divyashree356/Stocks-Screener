"""Core CLI group and shared objects."""

import logging

import click
from rich.console import Console

from src.analysis.accuracy_tracker import AccuracyTracker

console = Console()

# Initialize accuracy tracker
accuracy_tracker = AccuracyTracker()


@click.group()
def cli():
    """BTST Stock Screener - Buy Today Sell Tomorrow signals"""
    pass