from pydantic import BaseModel, ConfigDict, Field, Discriminator, TypeAdapter
from datetime import datetime
from typing import Annotated, Optional, List, Dict, Any, Literal, Union


# =============================================================================
# BASE EVENT CLASS
# =============================================================================

class GameEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp: datetime = Field(default_factory=datetime.now)
    event_id: str = Field(default_factory=lambda: f"evt_{datetime.now().timestamp()}")


# =============================================================================
# AGENT EVENTS - Things related to the player's agent
# =============================================================================

class AgentRegistered(GameEvent):
    """
    Fired when a new agent is created.
    Example: AgentRegistered(symbol="PLAYER_123", faction="AEGIS", credits=100000)
    """
    event_type: Literal["AgentRegistered"] = "AgentRegistered"
    symbol: str
    faction: str
    credits: int
    headquarters: str


class AgentCreditsChanged(GameEvent):
    """
    Fired whenever credits increase or decrease.

    old_credits and new_credits let you see the delta
    reason explains WHY (sold cargo, bought ship, etc.)
    """
    event_type: Literal["AgentCreditsChanged"] = "AgentCreditsChanged"
    old_credits: int
    new_credits: int
    delta: int  # new - old (positive = gained, negative = spent)
    reason: str  # "sold_cargo", "bought_ship", "contract_payment", etc.


# =============================================================================
# CONTRACT EVENTS - Things related to contracts
# =============================================================================


class ContractAccepted(GameEvent):
    """Fired when player accepts a contract"""
    event_type: Literal["ContractAccepted"] = "ContractAccepted"
    contract_id: str
    cargo_needed: str
    units_needed: int
    destination: str
    payment_on_completion: int


class ContractProgressUpdated(GameEvent):
    """
    Fired when contract progress changes.

    This lets you track progress without checking contract API repeatedly
    """
    event_type: Literal["ContractProgressUpdated"] = "ContractProgressUpdated"
    contract_id: str
    cargo_type: str
    units_delivered: int
    units_required: int
    percent_complete: float


class ContractFulfilled(GameEvent):
    """Fired when contract is completed"""
    event_type: Literal["ContractFulfilled"] = "ContractFulfilled"
    contract_id: str
    payment_received: int
    reputation_gained: int


# =============================================================================
# SHIP EVENTS - Things related to ships
# =============================================================================


class ShipPurchased(GameEvent):
    """Fired when a new ship is bought"""
    event_type: Literal["ShipPurchased"] = "ShipPurchased"
    ship_symbol: str
    ship_type: str
    cost: int
    location: str


class ShipNavigationStarted(GameEvent):
    """
    Fired when ship starts traveling.

    arrival_time lets you know when it will arrive
    """
    event_type: Literal["ShipNavigationStarted"] = "ShipNavigationStarted"
    ship_symbol: str
    from_waypoint: str
    to_waypoint: str
    distance: float
    fuel_consumed: int
    arrival_time: datetime


class ShipArrived(GameEvent):
    """Fired when ship reaches destination"""
    event_type: Literal["ShipArrived"] = "ShipArrived"
    ship_symbol: str
    waypoint: str
    fuel_remaining: int


class ShipDocked(GameEvent):
    """Fired when ship docks at a waypoint"""
    event_type: Literal["ShipDocked"] = "ShipDocked"
    ship_symbol: str
    waypoint: str


class ShipRefueled(GameEvent):
    """Fired when ship refuels"""
    event_type: Literal["ShipRefueled"] = "ShipRefueled"
    ship_symbol: str
    fuel_added: int
    cost: int
    fuel_current: int
    fuel_capacity: int



# =============================================================================
# MINING EVENTS - Mining operations
# =============================================================================


class MiningStarted(GameEvent):
    """Fired when ship starts mining"""
    event_type: Literal["MiningStarted"] = "MiningStarted"
    ship_symbol: str
    waypoint: str


class ResourcesExtracted(GameEvent):
    """
    Fired when resources are successfully mined.

    This is the "money shot" - you got stuff!
    """
    event_type: Literal["ResourcesExtracted"] = "ResourcesExtracted"
    ship_symbol: str
    waypoint: str
    resource: str
    units_extracted: int
    cargo_current: int
    cargo_capacity: int


class MiningCooldownStarted(GameEvent):
    """
    Fired when mining cooldown begins.

    cooldown_seconds tells you how long to wait
    """
    event_type: Literal["MiningCooldownStarted"] = "MiningCooldownStarted"
    ship_symbol: str
    cooldown_seconds: int
    cooldown_expires: datetime

# include surveying and mining

# =============================================================================
# CARGO EVENTS - Cargo management
# =============================================================================


class CargoSold(GameEvent):
    """Fired when cargo is sold at market"""
    event_type: Literal["CargoSold"] = "CargoSold"
    ship_symbol: str
    cargo_symbol: str
    units_sold: int
    credits_per_unit: int
    total_credits: int
    market_waypoint: str


class CargoPurchased(GameEvent):
    """Fired when cargo is bought at market"""
    event_type: Literal["CargoPurchased"] = "CargoPurchased"
    ship_symbol: str
    cargo_symbol: str
    units_bought: int
    credits_per_unit: int
    total_cost: int
    market_waypoint: str


class CargoDelivered(GameEvent):
    """Fired when cargo is delivered to contract"""

    event_type: Literal["CargoDelivered"] = "CargoDelivered"
    ship_symbol: str
    contract_id: str
    cargo_symbol: str
    units_delivered: int
    destination: str

# include when goods are exchange

# =============================================================================
# DECISION EVENTS - Player choices
# =============================================================================

#hmmm needs to be more specific
class PlayerDecisionMade(GameEvent):
    """
    Fired when player makes a choice in interactive mode.

    This helps you understand player behavior:
    - Do they always mine first?
    - Do they sell cargo or deliver immediately?
    - When do they refuel?
    """
    event_type: Literal["PlayerDecisionMade"] = "PlayerDecisionMade"
    decision: str  # "mine", "sell", "refuel", "deliver"
    context: Dict[str, Any]  # What was the game state when they decided?


# =============================================================================
# ERROR EVENTS - When things go wrong
# =============================================================================


class ErrorOccurred(GameEvent):
    """
    Fired when an error happens.

    Instead of just logging errors, we make them events!
    This lets you:
    - Replay to reproduce bugs
    - See patterns (e.g., always errors after mining)
    - Build error dashboards
    """
    event_type: Literal["ErrorOccurred"] = "ErrorOccurred"
    error_type: str
    error_message: str
    operation: str  # What were you trying to do?
    details: Optional[Dict[str, Any]] = None


GameEventUnion = Annotated[
    Union[
        AgentRegistered, AgentCreditsChanged,
        ContractAccepted, ContractProgressUpdated, ContractFulfilled,
        ShipPurchased, ShipNavigationStarted, ShipArrived, ShipDocked, ShipRefueled,
        MiningStarted, ResourcesExtracted, MiningCooldownStarted,
        CargoSold, CargoPurchased, CargoDelivered,
        PlayerDecisionMade, ErrorOccurred,
    ],
    Discriminator("event_type")
]
event_adapter = TypeAdapter(GameEventUnion)

# =============================================================================
# USAGE EXAMPLES (for learning)
# =============================================================================

if __name__ == "__main__":
    # Example 1: Create an event
    event = ResourcesExtracted(
        ship_symbol="SHIP-1",
        waypoint="X1-AB12-C3",
        resource="IRON_ORE",
        units_extracted=5,
        cargo_current=15,
        cargo_capacity=40
    )

    print("Event created:")
    print(event)
    print("\nAs JSON:")
    print(event.model_dump_json(indent=2))

    # Example 2: Try to modify (will fail - events are immutable!)
    try:
        event.units_extracted = 10  # This will raise an error!
    except Exception as e:
        print(f"\nCan't modify events: {e}")

    # Example 3: Convert to/from JSON
    event_json_str = event.model_dump_json()
    recreated_event = event_adapter.validate_json(event_json_str)
    print(f"\nRecreated event: {recreated_event}")
    print(f"Events are equal: {event == recreated_event}")
