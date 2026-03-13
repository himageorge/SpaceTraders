# SpaceTraders

A terminal-based Python game built on the [SpaceTraders API](https://spacetraders.io). 
You play as an agent fulfilling delivery contracts by mining resources, managing a fleet, and navigating the galaxy to trade goods.


## Architecture

The game uses **event sourcing** — every action is recorded as an immutable event and state is rebuilt by replaying them.

### `src/core/events.py`
All game events as Pydantic models

### `src/core/sql_event_store.py`
SQLite-backed event store (`game_events.db`). Appends events and replays them to rebuild state.

### `src/core/game_state.py`
Read model rebuilt from events. Tracks:
- Agent credits, symbol, faction, headquarters
- Per-ship: location, fuel, cargo, inventory, status
- Per-contract: cargo needed, units delivered, fulfilled status

### `src/game_logic.py`
All game functions:
- Contract management: `get_or_create_contract`, `get_contract_requirements`
- Fleet: `buy_ship`, `navigate_ship_to_waypoint`, `dock_ship`, `refuel_ship`, `find_surveyor_ship`
- Mining: `mine_resources`, `mine_with_survey`, `analyze_mining_options`
- Cargo: `get_inventory`, `has_cargo_space`, `deliver_cargo_to_contract`, `sell_cargo`
- Markets: `find_market_for_goods`, `find_shipyard_with_ship_type`

### `src/main.py`
Entry point. Initialises the event store, agent, and API client, then calls `play_contract_game`.


---
## Dependencies
- `SpacePyTradersV2` — SpaceTraders API client
- `rich` — terminal formatting
- `pydantic` — event models
- `python-dotenv` — environment config
