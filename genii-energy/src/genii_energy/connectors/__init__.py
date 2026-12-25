"""Adapters to external data. A connector is `untested` until its test has succeeded from this installation."""

from genii_energy.connectors.core import Connector, ConnectorError, Feed, Fetched, Places, Points
from genii_energy.connectors.registry import CONNECTORS

__all__ = ["CONNECTORS", "Connector", "ConnectorError", "Feed", "Fetched", "Places", "Points"]
