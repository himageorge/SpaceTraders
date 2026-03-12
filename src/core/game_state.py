"""
Game State - Rebuild current state by replaying events

This is the "read model" in event sourcing. Instead of storing mutable state
directly, we derive it from the event history. This means:
- State can always be rebuilt from scratch
- No mismatch between "what happened" and "current state"
- Easy to add new views of the same data later
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Optional

from core.events import (
    GameEvent,
    AgentRegistered, AgentCreditsChanged,
    ContractAccepted, ContractProgressUpdated, ContractFulfilled,
    ShipPurchased, ShipNavigationStarted, ShipArrived, ShipDocked, ShipRefueled,
    MiningStarted, ResourcesExtracted, MiningCooldownStarted,
    CargoSold, CargoPurchased, CargoDelivered,
    PlayerDecisionMade, ErrorOccurred,
)
from core.sql_event_store import SQLEventStore


# =============================================================================
# STATE MODELS (mutable — unlike events, state changes over time)
# =============================================================================

class ShipState(BaseModel):
    symbol: str
    ship_type: str
    location: str
    fuel_current: int = 0
    fuel_capacity: int = 0
    cargo_current: int = 0
    cargo_capacity: int = 0
    inventory: dict[str, int] = Field(default_factory=dict)
    status: str = "IDLE"  # IDLE, DOCKED, IN_TRANSIT, MINING, COOLDOWN


class ContractState(BaseModel):
    contract_id: str
    cargo_needed: str
    units_needed: int
    units_delivered: int = 0
    destination: str
    payment: int
    fulfilled: bool = False


# =============================================================================
# GAME STATE - The main read model
# =============================================================================

class GameState(BaseModel):
    agent_symbol: str = ""
    faction: str = ""
    headquarters: str = ""
    credits: int = 0
    ships: dict[str, ShipState] = Field(default_factory=dict)
    contracts: dict[str, ContractState] = Field(default_factory=dict)

    # -------------------------------------------------------------------------
    # Core: apply a single event to update state
    # -------------------------------------------------------------------------
    """
        Update state based on an event.
    
        This is a big isinstance switch — one branch per event type.
        Each branch reads fields from the (immutable) event and mutates
        the (mutable) state accordingly.
    """
    def apply(self, event: GameEvent) -> None:
        # --- Agent events ---------------------------------------------------

        if isinstance(event, AgentRegistered):
            self.agent_symbol = event.symbol
            self.faction = event.faction
            self.headquarters = event.headquarters
            self.credits = event.credits

        elif isinstance(event, AgentCreditsChanged):
            self.credits = event.new_credits

        # --- Contract events -------------------------------------------------

        elif isinstance(event, ContractAccepted):
            self.contracts[event.contract_id] = ContractState(
                contract_id=event.contract_id,
                cargo_needed=event.cargo_needed,
                units_needed=event.units_needed,
                destination=event.destination,
                payment=event.payment_on_completion,
            )

        elif isinstance(event, ContractProgressUpdated):
            contract = self.contracts.get(event.contract_id)
            if contract:
                contract.units_delivered = event.units_delivered

        elif isinstance(event, ContractFulfilled):
            contract = self.contracts.get(event.contract_id)
            if contract:
                contract.fulfilled = True

        # --- Ship events -----------------------------------------------------

        elif isinstance(event, ShipPurchased):
            self.ships[event.ship_symbol] = ShipState(
                symbol=event.ship_symbol,
                ship_type=event.ship_type,
                location=event.location,
            )

        elif isinstance(event, ShipNavigationStarted):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.status = "IN_TRANSIT"
                ship.location = event.to_waypoint

        elif isinstance(event, ShipArrived):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.location = event.waypoint
                ship.fuel_current = event.fuel_remaining
                ship.status = "IDLE"

        elif isinstance(event, ShipDocked):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.location = event.waypoint
                ship.status = "DOCKED"

        elif isinstance(event, ShipRefueled):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.fuel_current = event.fuel_current
                ship.fuel_capacity = event.fuel_capacity

        # --- Mining events ---------------------------------------------------

        elif isinstance(event, MiningStarted):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.status = "MINING"

        elif isinstance(event, ResourcesExtracted):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.inventory[event.resource] = (
                    ship.inventory.get(event.resource, 0) + event.units_extracted
                )
                ship.cargo_current = event.cargo_current
                ship.cargo_capacity = event.cargo_capacity

        elif isinstance(event, MiningCooldownStarted):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.status = "COOLDOWN"

        # --- Cargo events ----------------------------------------------------

        elif isinstance(event, CargoSold):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                held = ship.inventory.get(event.cargo_symbol, 0)
                remaining = held - event.units_sold
                if remaining > 0:
                    ship.inventory[event.cargo_symbol] = remaining
                else:
                    ship.inventory.pop(event.cargo_symbol, None)
                ship.cargo_current -= event.units_sold

        elif isinstance(event, CargoPurchased):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                ship.inventory[event.cargo_symbol] = (
                    ship.inventory.get(event.cargo_symbol, 0) + event.units_bought
                )
                ship.cargo_current += event.units_bought

        elif isinstance(event, CargoDelivered):
            ship = self.ships.get(event.ship_symbol)
            if ship:
                held = ship.inventory.get(event.cargo_symbol, 0)
                remaining = held - event.units_delivered
                if remaining > 0:
                    ship.inventory[event.cargo_symbol] = remaining
                else:
                    ship.inventory.pop(event.cargo_symbol, None)
                ship.cargo_current -= event.units_delivered

        # --- Informational events (no state change) --------------------------

        elif isinstance(event, (PlayerDecisionMade, ErrorOccurred)):
            pass

    # -------------------------------------------------------------------------
    # Rebuild state from an event store
    # -------------------------------------------------------------------------

    @classmethod
    def from_event_store(cls, store: SQLEventStore) -> GameState:
        """Replay every event in the store to reconstruct current state."""
        state = cls()
        for event in store.get_all_events():
            state.apply(event)
        return state

    # -------------------------------------------------------------------------
    # Helper query methods
    # -------------------------------------------------------------------------

    def get_ship(self, symbol: str) -> Optional[ShipState]:
        """Get a ShipState by symbol, or None if not found."""
        return self.ships.get(symbol)

    def get_active_contracts(self) -> list[ContractState]:
        """Return all contracts that haven't been fulfilled yet."""
        return [c for c in self.contracts.values() if not c.fulfilled]

    def get_ship_cargo(self, symbol: str) -> dict[str, int]:
        """Return the inventory dict for a ship (empty dict if ship unknown)."""
        ship = self.ships.get(symbol)
        return dict(ship.inventory) if ship else {}



