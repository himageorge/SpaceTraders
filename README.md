# SpaceTraders

A terminal-based Python game built on the [SpaceTraders API](https://spacetraders.io). 
You play as an agent fulfilling delivery contracts by mining resources, managing a fleet, and navigating the galaxy.

## Features

### Game Loop
- Register a new agent or load an existing one from `token.secret`
- Automatically accept and track delivery contracts
- Interactive terminal menu at every decision point — nothing happens without your input

### Mining
- **Direct mining** — send your mining drone to an asteroid and extract resources
- **Survey + mine** — use a surveyor ship to find deposits first, then extract targeted resources
  - Auto-selects surveys containing the contract resource
  - Falls back to letting you pick from the survey list if none match
  - If survey fails, asks whether to mine directly instead

### Fleet Management
- Automatically finds your mining drone (EXCAVATOR role)
- Detects if any ship in your fleet has a surveyor mount
- Can purchase new ships mid-game (mining drones, surveyor ships) if you need them
- Navigates ships to waypoints and waits for arrival before proceeding

### Analysis
Before each mining run, the game analyses:
- Current fuel vs estimated fuel needed for the trip
- Whether you have a surveyor available
- Gives warnings (critical fuel, no surveyor) and recommendations (survey vs direct)

### Cargo & Delivery
- Check cargo at any time — shows what's on the ship and flags contract resources
- Prompts to deliver when you have enough of the contract resource
- Tracks delivered units across sessions via the event store

---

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

## Setup

1. Clone the repo
2. Create a `.env` file with your SpaceTraders account token:
   ```
   SPACETRADERS_ACCOUNT_TOKEN=your_token_here
   ```
3. Install dependencies:
   ```
   pip install -r requirements.txt
   ```
4. Run the game:
   ```
   cd src
   python main.py
   ```

---
## Dependencies
- `SpacePyTradersV2` — SpaceTraders API client
- `rich` — terminal formatting
- `pydantic` — event models
- `python-dotenv` — environment config