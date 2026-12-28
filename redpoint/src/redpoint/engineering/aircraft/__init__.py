"""Shared aircraft model for GUI, CLI, exports and future analysis adapters."""

from .model import AircraftModel, Component, GeometryDefinition, from_workflow
from .configurations import add_configuration, resolve_configuration, update_configuration, remove_configuration

__all__ = ["AircraftModel", "Component", "GeometryDefinition", "from_workflow", "add_configuration", "resolve_configuration", "update_configuration", "remove_configuration"]
