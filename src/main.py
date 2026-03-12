"""
SpaceTraders Game - Main Entry Point
Simplified version using game_logic module
"""
import os
from datetime import datetime

from dotenv import load_dotenv
from rich.console import Console
import SpacePyTradersV2.client as client
from game_logic import play_contract_game
from core.sql_event_store import SQLEventStore
from core.game_state import GameState
from core.events import AgentRegistered

console = Console()
load_dotenv()


def get_saved_token():
    """Load token from file"""
    try:
        with open("../token.secret", "r") as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def save_token(token):
    """Save token to file"""
    with open("../token.secret", "w") as f:
        f.write(token)


def initialize_agent():
    """Register new agent or load existing one"""
    acc_token = os.getenv('SPACETRADERS_ACCOUNT_TOKEN')
    agent_token = get_saved_token()
    # Try to get existing agent
    agent = None


    if agent_token:
        try:
            agent = client.Agent(token=agent_token).get_agent()
            console.print(f"[green]Loaded agent: {agent}[/green]")
        except Exception as e:
            console.print(f"[yellow]Could not load agent: {e}[/yellow]")
            agent = None

    # Register new agent if needed
    if not agent:
        console.print("[blue]Registering new agent...[/blue]")

        # Keep trying until we get a valid symbol or user quits
        symbol = input("Enter an agent symbol (3-14 characters, or 'quit' to exit): ").strip().upper()
        if symbol.lower() == 'quit':
            console.print("[yellow]Registration cancelled. Exiting.[/yellow]")
            return

        while(not symbol or len(symbol) < 3 or len(symbol) > 14):
            console.print("[red]Symbol must be 3-14 characters! Please try again.[/red]")
            symbol = input("Enter an agent symbol (3-14 characters, or 'quit' to exit): ").strip().upper()

        faction = input("Enter faction (...) or press Enter for AEGIS: ").strip().upper()
        if not faction:
            faction = "AEGIS"
            console.print(f"[cyan]Using default faction: {faction}[/cyan]")

        # SDK returns False on error, not exception
        registered = client.Agent().register_new_agent(
            symbol, account_token=acc_token, faction=faction
        )

        # Check if registration failed (SDK returns False)
        if registered is False:
            console.print(f"[red]Registration failed for symbol '{symbol}'.[/red]")
            console.print(
                "[yellow]This usually means the symbol is already taken or there was a server error.[/yellow]")
            console.print("[yellow]Please try a different name.[/yellow]")


        # Check if we got valid data back
        if not registered or "token" not in registered:
            console.print("[red]Unexpected response from server. Please try again.[/red]")


        # Success! Save token and get agent
        try:
            new_token = registered["token"]
            save_token(new_token)
            agent_token = new_token
            agent = client.Agent(token=agent_token).get_agent()
            console.print(f"[green]New agent '{symbol}' registered successfully![/green]")

        except Exception as e:
            console.print(f"[red]Error saving token: {e}[/red]")
            retry = input("Try again? (y/n): ").strip().lower()
            if retry != 'y':
                console.print("[yellow]Exiting.[/yellow]")
                return
            return None, None
    return agent, agent_token


def main():
    """Main game entry point"""
    console.print("\n[bold cyan]═══════════════════════════════════════[/bold cyan]")
    console.print("[bold cyan]   SPACETRADERS: CONTRACT GAME   [/bold cyan]")
    console.print("[bold cyan]═══════════════════════════════════════[/bold cyan]\n")

    # Initialize event store
    store = SQLEventStore("game_events.db")

    # Initialize agent
    agent, agent_token = initialize_agent()
    # Record agent registration if this is a fresh store or if the existing store has an expired agent
    agent_data = store.get_agent_data()
    if agent_data:
        print("registered new agent!")
        expired = agent_data["timestamp"] - datetime.today().timestamp()
        if expired < 0:
            store.append(AgentRegistered(
                symbol=agent.symbol,
                faction=str(agent.starting_faction),
                credits=agent.credits,
                headquarters=agent.headquarters,
            ))
    else:
        print("registered and its ")
        store.append(AgentRegistered(
            symbol=agent.symbol,
            faction=str(agent.starting_faction),
            credits=agent.credits,
            headquarters=agent.headquarters,
        ))

    # Rebuild local state from event history
    state = GameState.from_event_store(store)

    # Create API client
    api = client.Api(agent.symbol, agent_token)

    # Display initial status
    #console.print(f"\n[bold]Agent:[/bold] {state.agent_symbol}")
    #console.print(f"[bold]Credits:[/bold] {state.credits}")
    #console.print(f"[bold]Headquarters:[/bold] {state.headquarters}")
    #console.print(f"[bold]Ships:[/bold] {len(state.ships)}")
    #console.print(f"[bold]Active contracts:[/bold] {len(state.get_active_contracts())}\n")

    # Play the game!
    play_contract_game(api, store, state)



if __name__ == "__main__":
    main()