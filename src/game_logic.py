"""
SpaceTraders Game Logic
Organized functions for playing the contract fulfillment game
"""
import time
import math
from datetime import datetime
from rich.console import Console
import SpacePyTradersV2.client as client
from core.sql_event_store import SQLEventStore
from core.game_state import GameState
from core.events import (
    AgentCreditsChanged, ResourcesExtracted,
    ShipPurchased, ShipNavigationStarted, ShipArrived,
    ShipDocked, ShipRefueled,
    ContractAccepted, MiningStarted, MiningCooldownStarted,
    CargoSold, CargoDelivered,
)

console = Console()


def record(store, state, event):
    """Persist event to store and update local state in one step."""
    if store:
        store.append(event)
    if state:
        state.apply(event)


class NoMarketFoundError(Exception):
    """Raised when no market is found for specific goods"""

    def __init__(self, cargo_symbol, system_symbol, markets_checked):
        self.cargo_symbol = cargo_symbol
        self.system_symbol = system_symbol
        self.markets_checked = markets_checked
        super().__init__(
            f"No market found in {system_symbol} that buys {cargo_symbol}. "
            f"Checked {markets_checked} markets."
        )


# =============================================================================
# CONTRACT MANAGEMENT
# =============================================================================

def get_or_create_contract(api, store=None, state=None):
    """Get current contract or negotiate a new one if none exists"""
    contracts = api.contracts.list_contracts()['contracts']

    if not contracts:
        console.print("[yellow]No contracts found. Negotiating new contract...[/yellow]")
        ships = api.fleet.list_ships()['ships']

        if not ships:
            raise Exception("No ships available to negotiate contract!")

        first_ship = ships[0]
        api.fleet.dock_ship(first_ship.symbol)  # ship symbol name right?
        new_contract = api.fleet.negotiate_contract(first_ship.symbol)
        contracts.append(new_contract)
        #console.print("[green]New contract negotiated![/green]")

    # Accept the contract if not already accepted
    current_contract = contracts[0]
    if not current_contract.accepted:
        api.contracts.accept_contract(current_contract.id)
        #console.print(f"[green]Contract {current_contract.id} accepted![/green]")

        if current_contract.terms.deliver:
            delivery = current_contract.terms.deliver[0]
            record(store, state, ContractAccepted(
                contract_id=current_contract.id,
                cargo_needed=delivery.trade_symbol,
                units_needed=delivery.units_required,
                destination=delivery.destination_symbol,
                payment_on_completion=current_contract.terms.payment.on_fulfilled,
            ))

    return current_contract


def get_contract_requirements(contract):
    """Extract what goods and quantity are needed for the contract"""
    if not contract.terms.deliver:
        console.print("No contract requirements- why?")
    delivery = contract.terms.deliver[0]
    return delivery.trade_symbol, delivery.destination_symbol, delivery.units_required, delivery.units_fulfilled


def is_contract_fulfilled(contract):
    """Check if contract is complete"""
    return contract.fulfilled


# =============================================================================
# FLEET MANAGEMENT
# =============================================================================

def get_ships_by_role(api, role):
    """Get all ships with a specific role (e.g., 'EXCAVATOR', 'COMMAND')"""
    ships = api.fleet.list_ships()['ships']
    return [ship for ship in ships if ship.registration.role == role]


def has_mining_drone(api):
    """Check if we have any mining drones"""
    excavators = get_ships_by_role(api, 'EXCAVATOR')
    return len(excavators) > 0


def find_shipyard_with_ship_type(api, system_symbol, ship_type):
    """Find a shipyard in the system that sells the specified ship type"""
    waypoints = api.systems.list_waypoints_in_system(system_symbol, traits="SHIPYARD")['waypoints']

    for waypoint in waypoints:
        console.print(f"[blue]Checking shipyard: {waypoint.symbol}[/blue]")
        shipyard_data = api.systems.get_shipyard(system_symbol, waypoint.symbol)
        console.log("SHIPYARD DATA")
        for available_ships in shipyard_data.ship_types:
            if ship_type in available_ships.type:
                console.print(f"[green]Found {ship_type} at {waypoint.symbol}[/green]")
                return waypoint.symbol

    return None


def buy_ship(api, ship_type, store=None, state=None):
    """Purchase a ship of the specified type"""
    ships = api.fleet.list_ships()['ships']

    if not ships:
        raise Exception("No ships available to navigate to shipyard!")

    first_ship = ships[0]
    system_symbol = first_ship.nav.system_symbol

    # Find shipyard
    shipyard_waypoint = find_shipyard_with_ship_type(api, system_symbol, ship_type)

    if not shipyard_waypoint:
        console.print(f"[red]No shipyard found selling {ship_type}[/red]")
        return None

    # can i navigate to shipyard????
    # Navigate to shipyard
    navigate_ship_to_waypoint(api, first_ship.symbol, shipyard_waypoint, store, state)

    # Purchase ship
    console.print(f"[yellow]Purchasing {ship_type}...[/yellow]")
    result = api.fleet.purchase_ship(ship_type, shipyard_waypoint)
    #console.print(f"[green]Ship purchased: {result}[/green]")

    if result:
        txn = result['transaction']
        record(store, state, ShipPurchased(
            ship_symbol=txn.ship_symbol,
            ship_type=txn.ship_type,
            cost=txn.price,
            location=txn.waypoint_symbol,
        ))
        record(store, state, AgentCreditsChanged(
            old_credits=result['agent'].credits + txn.price,
            new_credits=result['agent'].credits,
            delta=-txn.price,
            reason="bought_ship",
        ))

    return result


# =============================================================================
# NAVIGATION
# =============================================================================

def navigate_ship_to_waypoint(api, ship_symbol, waypoint_symbol, store=None, state=None):
    """Navigate a ship to a waypoint and wait for arrival"""
    ship_state = state.get_ship(ship_symbol) if state else None

    # Already at destination — check local state first, fall back to API
    if ship_state:
        if ship_state.location == waypoint_symbol:
            console.print(f"[blue]Ship {ship_symbol} already at {waypoint_symbol}[/blue]")
            return
        from_waypoint = ship_state.location
        need_orbit = ship_state.status == "DOCKED"
    else:
        ship = api.fleet.get_ship(ship_symbol)
        if ship.nav.waypoint_symbol == waypoint_symbol:
            console.print(f"[blue]Ship {ship_symbol} already at {waypoint_symbol}[/blue]")
            return
        from_waypoint = ship.nav.waypoint_symbol
        need_orbit = ship.nav.status == "DOCKED"

    # Orbit if needed
    if need_orbit:
        api.fleet.orbit_ship(ship_symbol)

    # Navigate
    console.print(f"[yellow]Navigating {ship_symbol} to {waypoint_symbol}...[/yellow]")
    nav_result = api.fleet.navigate_ship(ship_symbol, waypoint_symbol)

    if nav_result:
        fuel_consumed = 0
        if nav_result['fuel'].consumed:
            fuel_consumed = nav_result['fuel'].consumed.amount
        arrival_str = nav_result['nav'].route.arrival
        arrival_time = datetime.fromisoformat(arrival_str)
        record(store, state, ShipNavigationStarted(
            ship_symbol=ship_symbol,
            from_waypoint=from_waypoint,
            to_waypoint=waypoint_symbol,
            distance=0.0,
            fuel_consumed=fuel_consumed,
            arrival_time=arrival_time,
        ))

    # Wait for arrival based on nav arrival time
    if nav_result:
        arrival_time = datetime.fromisoformat(nav_result['nav'].route.arrival.replace('Z', '+00:00'))
        now = datetime.now(arrival_time.tzinfo)
        seconds_to_wait = (arrival_time - now).total_seconds()
        if seconds_to_wait > 0:
            console.print(f"[cyan]Waiting {seconds_to_wait:.0f} seconds for arrival...[/cyan]")
            time.sleep(seconds_to_wait + 2)
    ship = api.fleet.get_ship(ship_symbol)

    record(store, state, ShipArrived(
        ship_symbol=ship_symbol,
        waypoint=waypoint_symbol,
        fuel_remaining=ship.fuel.current,
    ))

    console.print(f"[green]Arrived at {waypoint_symbol}[/green]")


def dock_ship(api, ship_symbol, store=None, state=None):
    """Dock a ship if it's not already docked"""
    ship_state = state.get_ship(ship_symbol) if state else None

    # Check local state first, fall back to API
    already_docked = ship_state.status == "DOCKED" if ship_state else api.fleet.get_ship(ship_symbol).nav.status == "DOCKED"

    if not already_docked:
        nav_result = api.fleet.dock_ship(ship_symbol)
        if nav_result:
            record(store, state, ShipDocked(
                ship_symbol=ship_symbol,
                waypoint=nav_result.waypoint_symbol,
            ))
        console.print(f"[green]Ship {ship_symbol} docked[/green]")


def calculate_distance(x1, y1, x2, y2):
    return math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2)


def refuel_ship(api, ship_symbol, distance, flight_mode, store=None, state=None):
    ship_state = state.get_ship(ship_symbol) if state else None

    # Dock first if needed
    if ship_state:
        if ship_state.status != "DOCKED":
            dock_ship(api, ship_symbol, store, state)
        console.log(f'ship fuel: {ship_state.fuel_current}')
        console.log(f'ship fuel capacity: {ship_state.fuel_capacity}')
    else:
        ship = api.fleet.get_ship(ship_symbol)
        if ship.nav.status != "DOCKED":
            dock_ship(api, ship_symbol, store, state)
        console.log(f'ship fuel: {ship.fuel.current}')
        console.log(f'ship fuel capacity: {ship.fuel.capacity}')

    fuel_needed = estimate_fuel_required(distance, flight_mode)
    console.log(f'ship fuel needed: {fuel_needed}')
    result = api.fleet.refuel_ship(ship_symbol, fuel_needed)

    if result:
        record(store, state, ShipRefueled(
            ship_symbol=ship_symbol,
            fuel_added=result['transaction'].units,
            cost=result['transaction'].total_price,
            fuel_current=result['fuel'].current,
            fuel_capacity=result['fuel'].capacity,
        ))
        record(store, state, AgentCreditsChanged(
            old_credits=result['agent'].credits + result['transaction'].total_price,
            new_credits=result['agent'].credits,
            delta=-result['transaction'].total_price,
            reason="refuel",
        ))

    console.log(f'ship fuel after refueling: {result["fuel"].current if result else "unknown"}')


def estimate_fuel_required(distance, flight_mode):
    """
    Estimate fuel required for navigation.

    Flight modes and their multipliers:
    - DRIFT:   1 fuel (always, regardless of distance) - very slow
    - STEALTH: ~distance (1x multiplier) - slow, hidden
    - CRUISE:  ~distance (1x multiplier) - normal speed (default)
    - BURN:    ~2x distance (2x multiplier) - fastest, most fuel

    Note: There's always a minimum of 1 fuel consumed.
    """
    flight_multipliers = {
        "DRIFT": 0,  # Always 1 fuel total
        "STEALTH": 1,
        "CRUISE": 1,
        "BURN": 2
    }

    multiplier = flight_multipliers.get(flight_mode, 1)

    if flight_mode == "DRIFT":
        return 1

    # Round up distance, apply multiplier, minimum 1
    fuel = max(1, math.ceil(distance) * multiplier)
    return fuel


# =============================================================================
# MINING OPERATIONS
# =============================================================================

def find_surveyor_ship(api):
    """Return the symbol of the first ship with a surveyor mount, or None."""
    ships = api.fleet.list_ships()['ships']
    for ship in ships:
        if check_surveyor_capability(api, ship.symbol):
            return ship.symbol
    return None


def check_surveyor_capability(api, ship_symbol):
    try:
        mounts = api.fleet.get_mounts(ship_symbol)
        if not mounts:
            return False
        return any('SURVEY' in str(mount.symbol) for mount in mounts)
    except:
        return False


def analyze_mining_options(api, ship_symbol, distance, surveyor_symbol=None, state=None):
    has_surveyor = bool(surveyor_symbol) or check_surveyor_capability(api, ship_symbol)
    fuel_needed = estimate_fuel_required(distance, flight_mode="CRUISE")  # change this later

    # Read fuel from local state if available, otherwise hit API
    ship_state = state.get_ship(ship_symbol) if state else None
    fuel_current = ship_state.fuel_current if ship_state else api.fleet.get_ship(ship_symbol).fuel.current

    options = {
        'can_survey': has_surveyor,
        'can_mine_direct': True,  # Can always mine directly
        'should_refuel': False,
        'warnings': [],
        'recommendations': []
    }

    # Analyze fuel situation
    if fuel_current <= fuel_needed:
        options['warnings'].append({
            'level': 'critical',
            'message': f'CRITICAL FUEL LEVEL: {fuel_needed}! Refuel immediately to avoid being stranded.'
        })
        options['should_refuel'] = True
        options['can_survey'] = False  # Too risky
        options['recommendations'].append('Go to nearest marketplace and refuel')

    elif fuel_current <= 1.5 * fuel_needed:
        options['recommendations'].append('Medium fuel - your choice:')
        if has_surveyor:
            options['recommendations'].append('  • Survey: Better yield, more fuel used')
        options['recommendations'].append('  • Direct: Lower yield, conserves fuel')

    else:  # fuel >= 1.5*fuel_needed
        options['warnings'].append({
            'level': 'info',
            'message': 'Fuel is good!'})
        if has_surveyor:
            options['recommendations'].append('Survey recommended - you have fuel to spare')
        else:
            options['recommendations'].append('Direct mining available')

    # Surveyor capability
    if not has_surveyor:
        options['warnings'].append({
            'level': 'info',
            'message': 'No surveyor mount - only direct mining available'
        })

    return options


def find_mining_location(api, system_symbol, waypoint_type="ENGINEERED_ASTEROID"):
    waypoints = api.systems.list_waypoints_in_system(system_symbol, type=waypoint_type)

    if waypoints['waypoints']:
        return waypoints['waypoints']

    # Fallback to ASTEROID_FIELD if ENGINEERED_ASTEROID not found --- whyy??
    if waypoint_type == "ENGINEERED_ASTEROID":
        return find_mining_location(api, system_symbol, waypoint_type="ASTEROID_FIELD")

    return None


def mine_resources(api, ship_symbol, waypoint_symbol, store=None, state=None):
    # Navigate to mining location
    navigate_ship_to_waypoint(api, ship_symbol, waypoint_symbol, store, state)

    # Orbit to prepare for extraction
    ship_state = state.get_ship(ship_symbol) if state else None
    is_docked = ship_state.status == "DOCKED" if ship_state else api.fleet.get_ship(ship_symbol).nav.status == "DOCKED"
    if is_docked:
        api.fleet.orbit_ship(ship_symbol)

    record(store, state, MiningStarted(
        ship_symbol=ship_symbol,
        waypoint=waypoint_symbol,
    ))

    # Extract resources
    console.print(f"[yellow]Extracting resources with {ship_symbol}...[/yellow]")
    extraction_result = api.fleet.extract_resources(ship_symbol)

    if extraction_result:
        ext_yield = extraction_result['extraction']['yield']
        cargo_after = extraction_result['cargo']
        record(store, state, ResourcesExtracted(
            ship_symbol=ship_symbol,
            waypoint=waypoint_symbol,
            resource=ext_yield.symbol,
            units_extracted=ext_yield.units,
            cargo_current=cargo_after.units,
            cargo_capacity=cargo_after.capacity,
        ))
        console.print(f"[green]Extraction complete! +{ext_yield.units} {ext_yield.symbol} (cargo: {cargo_after.units}/{cargo_after.capacity})[/green]")

    # Wait for cooldown — need API for real-time timing
    cooldown = api.fleet.get_ship_cooldown(ship_symbol)
    if cooldown and cooldown.total_seconds > 0:
        record(store, state, MiningCooldownStarted(
            ship_symbol=ship_symbol,
            cooldown_seconds=cooldown.total_seconds,
            cooldown_expires=datetime.fromisoformat(cooldown.expiration) if cooldown.expiration else datetime.now(),
        ))
        console.print(f"[cyan]Cooldown: {cooldown.total_seconds} seconds[/cyan]")
        time.sleep(cooldown.total_seconds + 2)

    return extraction_result


def mine_with_survey(api, ship_symbol, waypoint_symbol, cargo_needed=None, store=None, state=None):
    navigate_ship_to_waypoint(api, ship_symbol, waypoint_symbol, store, state)

    ship_state = state.get_ship(ship_symbol) if state else None
    is_docked = ship_state.status == "DOCKED" if ship_state else api.fleet.get_ship(ship_symbol).nav.status == "DOCKED"
    if is_docked:
        api.fleet.orbit_ship(ship_symbol)

    # Create survey first
    console.print(f"[yellow]Surveying {waypoint_symbol}...[/yellow]")
    survey_result = api.fleet.create_survey(ship_symbol)
    if not survey_result:
        console.print("[red]Survey failed.[/red]")
        choice = console.input("Mine directly instead? (y/n) > ").strip().lower()
        if choice == 'y':
            return mine_resources(api, ship_symbol, waypoint_symbol, store, state)
        return None

    surveys = survey_result['surveys']
    survey_cooldown = survey_result['cooldown']

    # Show what each survey found and pick the best one
    console.print("\n[bold]Surveys found:[/bold]")
    for i, s in enumerate(surveys):
        deposits = ', '.join(d.symbol for d in s.deposits)
        console.print(f"  [{i+1}] size: {s.size} — {deposits}", markup=False)

    # Auto-pick if one contains the contract resource, otherwise ask
    chosen = None
    if cargo_needed:
        for s in surveys:
            if any(d.symbol == cargo_needed for d in s.deposits):
                console.print(f"[green]Auto-selecting survey with {cargo_needed}[/green]")
                chosen = s
                break

    if not chosen:
        if len(surveys) == 1:
            chosen = surveys[0]
        else:
            pick = console.input(f"Choose a survey (1-{len(surveys)}) > ").strip()
            try:
                chosen = surveys[int(pick) - 1]
            except (ValueError, IndexError):
                console.print("[red]Invalid choice, using first survey.[/red]")
                chosen = surveys[0]

    # Wait for survey cooldown
    if survey_cooldown and survey_cooldown.total_seconds > 0:
        console.print(f"[cyan]Survey cooldown: {survey_cooldown.total_seconds} seconds[/cyan]")
        time.sleep(survey_cooldown.total_seconds + 2)

    record(store, state, MiningStarted(ship_symbol=ship_symbol, waypoint=waypoint_symbol))
    console.print(f"[yellow]Extracting with survey on {ship_symbol}...[/yellow]")
    extraction_result = api.fleet.extract_resources_with_survey(ship_symbol, chosen)

    if extraction_result:
        ext_yield = extraction_result['extraction']['yield']
        cargo_after = extraction_result['cargo']
        record(store, state, ResourcesExtracted(
            ship_symbol=ship_symbol,
            waypoint=waypoint_symbol,
            resource=ext_yield.symbol,
            units_extracted=ext_yield.units,
            cargo_current=cargo_after.units,
            cargo_capacity=cargo_after.capacity,
        ))
        console.print(f"[green]Extraction complete! +{ext_yield.units} {ext_yield.symbol} (cargo: {cargo_after.units}/{cargo_after.capacity})[/green]")

    cooldown = api.fleet.get_ship_cooldown(ship_symbol)
    if cooldown and cooldown.total_seconds > 0:
        record(store, state, MiningCooldownStarted(
            ship_symbol=ship_symbol,
            cooldown_seconds=cooldown.total_seconds,
            cooldown_expires=datetime.fromisoformat(cooldown.expiration) if cooldown.expiration else datetime.now(),
        ))
        console.print(f"[cyan]Cooldown: {cooldown.total_seconds} seconds[/cyan]")
        time.sleep(cooldown.total_seconds + 2)

    return extraction_result


# =============================================================================
# CARGO & DELIVERY
# =============================================================================

def has_cargo_space(api, ship_symbol, state=None):
    """Check if ship has available cargo space"""
    ship_state = state.get_ship(ship_symbol) if state else None
    if ship_state:
        return ship_state.cargo_current < ship_state.cargo_capacity
    cargo = api.fleet.get_ship_cargo(ship_symbol)
    return cargo.units < cargo.capacity


def has_required_cargo(api, ship_symbol, cargo_symbol, required_amount):
    """Check if ship has enough of a specific cargo type"""
    inventory = api.fleet.get_ship_cargo(ship_symbol)

    for item in inventory:
        if item.symbol == cargo_symbol and item.units >= required_amount:
            return True

    return False


def get_inventory(api):
    ship_symbols = [ship.symbol for ship in api.fleet.list_ships()['ships']]
    print(ship_symbols)
    inventory_list = []

    for ship_symbol in ship_symbols:
        ship_inventory = api.fleet.get_ship_cargo(ship_symbol).inventory
        if ship_inventory:  #if its not == []
            inventory_list += ship_inventory
    print(inventory_list)
    return inventory_list


def deliver_cargo_to_contract(api, ship_symbol, contract_id, store=None, state=None):
    """Deliver cargo from ship to contract destination"""
    contract = api.contracts.get_contract(contract_id)
    cargo_symbol, destination, units_required, units_fulfilled = get_contract_requirements(contract)

    if not cargo_symbol:
        console.print("[red]No delivery requirements in contract[/red]")
        return

    # Navigate to destination
    navigate_ship_to_waypoint(api, ship_symbol, destination, store, state)

    # Dock at destination
    dock_ship(api, ship_symbol, store, state)

    # Check how much of the needed cargo we have — state or API
    ship_cargo = state.get_ship_cargo(ship_symbol) if state else None
    if ship_cargo and cargo_symbol in ship_cargo:
        units_to_deliver = min(ship_cargo[cargo_symbol], units_required)
    else:
        cargo_obj = api.fleet.get_ship_cargo(ship_symbol)
        units_to_deliver = 0
        for item in cargo_obj.inventory:
            if item.symbol == cargo_symbol:
                units_to_deliver = min(item.units, units_required)
                break

    if units_to_deliver > 0:
        console.print(f"[yellow]Delivering {units_to_deliver} units of {cargo_symbol}...[/yellow]")
        api.contracts.deliver_contract(contract_id, ship_symbol, cargo_symbol, units_to_deliver)
        console.print(f"[green]Delivered {units_to_deliver} units![/green]")

        record(store, state, CargoDelivered(
            ship_symbol=ship_symbol,
            contract_id=contract_id,
            cargo_symbol=cargo_symbol,
            units_delivered=units_to_deliver,
            destination=destination,
        ))


def sell_cargo(api, ship_symbol, cargo_symbol, units, store=None, state=None):
    """Sell cargo at the current location"""
    # Make sure we're docked
    dock_ship(api, ship_symbol, store, state)

    # Sell
    console.print(f"[yellow]Selling {units} units of {cargo_symbol}...[/yellow]")
    result = api.fleet.sell_cargo(ship_symbol, cargo_symbol, units)
    console.print(f"[green]Sold! Credits earned: {result}[/green]")

    if result:
        txn = result['transaction']
        record(store, state, CargoSold(
            ship_symbol=ship_symbol,
            cargo_symbol=txn.trade_symbol,
            units_sold=txn.units,
            credits_per_unit=txn.price_per_unit,
            total_credits=txn.total_price,
            market_waypoint=txn.waypoint_symbol,
        ))
        record(store, state, AgentCreditsChanged(
            old_credits=result['agent'].credits - txn.total_price,
            new_credits=result['agent'].credits,
            delta=txn.total_price,
            reason="sold_cargo",
        ))

    return result


def find_market_for_goods(api, system_symbol, cargo_symbol):
    """Find a marketplace that buys the specified goods"""
    waypoints = api.systems.list_waypoints_in_system(system_symbol, traits="MARKETPLACE")['waypoints']

    for waypoint in waypoints:
        market_data = api.systems.get_market(system_symbol, waypoint.symbol)

        # Check if this market imports our goods
        import_symbols = [item.symbol for item in market_data.imports]
        if cargo_symbol in import_symbols:
            return waypoint.symbol, market_data

    # No market found - raise helpful exception
    raise NoMarketFoundError(cargo_symbol, system_symbol, len(waypoints))


# =============================================================================
# MAIN GAME LOOP
# =============================================================================

def play_contract_game(api, store=None, state=None):
    """
    Main game loop: Get contract, fulfill it, win!
    """

    console.print("\n" + "=" * 60)
    console.print("[bold cyan]SPACETRADERS: CONTRACT FULFILLMENT GAME[/bold cyan]")
    console.print("=" * 60 + "\n")

    # Step 1: Get or create contract
    console.print("[bold]Step 1: Getting contract...[/bold]")
    contract = get_or_create_contract(api, store, state)
    cargo_needed, destination, units_needed, units_fulfilled = get_contract_requirements(contract)

    console.print(f"\n[green]CONTRACT DETAILS:[/green]")
    console.print(f"  Deliver: {units_needed} units of {cargo_needed}")
    console.print(f"  Destination: {destination}")
    console.print(f"  Payment on fulfillment: {contract.terms.payment.on_fulfilled} credits\n")

    # Step 2: Ensure we have a mining drone
    console.print("[bold]Step 2: Checking fleet...[/bold]")
    if not has_mining_drone(api):
        console.print("[yellow]No mining drone found. Purchasing one...[/yellow]")
        buy_ship(api, "SHIP_MINING_DRONE", store, state)
    else:
        console.print("[green]Mining drone ready![/green]")


    # Step 3: Find mining locations
    mining_drones = get_ships_by_role(api, 'EXCAVATOR')
    drone = mining_drones[0]
    console.print(f"\n[bold]Using drone: {drone.symbol}[/bold]\n")

    console.print("[bold]Step 3: Finding mining location...[/bold]")
    system_symbol = drone.nav.system_symbol
    mining_locations = find_mining_location(api, system_symbol)
    console.print(f"[green]Mining locations: {mining_locations}[/green]\n")

    # Step 4: Interactive mining loop
    console.print(f"[bold]Step 4: Mining {units_needed} units of {cargo_needed}...[/bold]")
    while units_fulfilled < units_needed:
        inventory = get_inventory(api)
        units_collected = sum(item.units for item in inventory if item.symbol == cargo_needed)
        console.print(f"\n[cyan]Delivered: {units_fulfilled}/{units_needed} | In cargo: {units_collected} units of {cargo_needed}[/cyan]")

        # Show available mining locations with analysis
        console.print("\n[bold]Available mining locations:[/bold]")
        surveyor_symbol = find_surveyor_ship(api)
        location_options = []
        for i, mining_location in enumerate(mining_locations):
            distance = calculate_distance(
                drone.nav.route.destination.x, drone.nav.route.destination.y,
                mining_location.x, mining_location.y
            )
            options = analyze_mining_options(api, drone.symbol, distance, surveyor_symbol, state)

            console.print(f"\n  [{i+1}] {mining_location.symbol} (distance: {distance:.0f})")
            for w in options['warnings']:
                color = "red" if w['level'] == 'critical' else "yellow"
                console.print(f"      [{color}]⚠ {w['message']}[/{color}]")
            for r in options['recommendations']:
                console.print(f"      [green]→ {r}[/green]")
            location_options.append((mining_location, options, distance))

        # Build action menu
        has_any_surveyor = any(opts['can_survey'] for _, opts, _ in location_options)
        console.print("\n[bold]What do you want to do?[/bold]")
        console.print("  [c]  Check cargo", markup=False)
        for i, (loc, opts, dist) in enumerate(location_options):
            if opts['should_refuel']:
                console.print(f"  [r{i+1}]  Refuel then go to {loc.symbol}", markup=False)
            if opts['can_mine_direct']:
                console.print(f"  [m{i+1}] Mine directly at {loc.symbol}", markup=False)
            if opts['can_survey']:
                console.print(f" [s{i+1}]  Survey + mine at {loc.symbol}", markup=False)
        if not has_any_surveyor:
            console.print("  [b]   Buy a ship with a surveyor mount", markup=False)
        console.print("  [q]   Quit", markup=False)

        choice = console.input("\n[bold]> [/bold]").strip().lower()

        if choice == 'q':
            console.print("[yellow]Exiting game loop.[/yellow]")
            return None

        elif choice == 'c':
            console.print("\n[bold]Current cargo:[/bold]")
            if inventory:
                for item in inventory:
                    flag = " ← contract needs this" if item.symbol == cargo_needed else ""
                    console.print(f"  {item.symbol}: {item.units} units{flag}")
            else:
                console.print("  (empty)")
            if units_collected > 0:
                still_need = max(0, units_needed - units_fulfilled - units_collected)
                if still_need == 0:
                    confirm = console.input(f"\nYou have enough {cargo_needed} to fulfill the contract. Deliver now? (y/n) > ").strip().lower()
                    if confirm == 'y':
                        deliver_cargo_to_contract(api, drone.symbol, contract.id, store, state)
                        contract_state = state.contracts.get(contract.id) if state else None
                        units_fulfilled = contract_state.units_delivered if contract_state else units_fulfilled
                        console.print(f"[green]Delivered! Contract progress: {units_fulfilled}/{units_needed}[/green]")
                else:
                    console.print(f"\nStill need {still_need} more units of {cargo_needed} before delivering.")

        elif choice == 'b':
            if has_any_surveyor:
                console.print("[yellow]You already have a ship with a surveyor mount.[/yellow]")
            else:
                confirm = console.input("Buy a SHIP_SURVEYOR? This costs credits. (y/n) > ").strip().lower()
                if confirm == 'y':
                    buy_ship(api, "SHIP_SURVEYOR", store, state)

        else:
            # Parse location-based commands like m1, r2, s1
            action = choice[0] if choice else ''
            try:
                loc_index = int(choice[1:]) - 1
                loc, opts, dist = location_options[loc_index]
            except (ValueError, IndexError):
                console.print("[red]Unknown command.[/red]")
                continue

            if action == 'r':
                if opts['should_refuel']:
                    refuel_ship(api, drone.symbol, dist, "CRUISE", store, state)
                else:
                    console.print("[yellow]Refuel not needed for this location.[/yellow]")
            elif action == 'm':
                if opts['can_mine_direct']:
                    mine_resources(api, drone.symbol, loc.symbol, store, state)
                else:
                    console.print("[red]Cannot mine directly here.[/red]")
            elif action == 's':
                if opts['can_survey']:
                    mine_with_survey(api, surveyor_symbol, loc.symbol, cargo_needed, store, state)
                else:
                    console.print("[red]No surveyor mount available.[/red]")
            else:
                console.print("[red]Unknown command.[/red]")

    # Step 5: Deliver cargo
    console.print(f"\n[bold]Step 5: Delivering cargo to {destination}...[/bold]")
    deliver_cargo_to_contract(api, drone.symbol, contract.id, store, state)

    # Step 6: Fulfill contract
    console.print("\n[bold]Step 6: Fulfilling contract...[/bold]")
    result = api.contracts.fulfill_contract(contract.id)

    console.print("\n" + "=" * 60)
    console.print("[bold green]CONTRACT FULFILLED! YOU WIN![/bold green]")
    console.print("=" * 60 + "\n")

    return result



