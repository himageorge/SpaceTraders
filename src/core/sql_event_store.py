import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Dict, Any
from contextlib import contextmanager

# Import your event classes
from core.events import GameEvent, event_adapter


class SQLEventStore:

    def __init__(self, db_path: str = "game_events.db"):
        """
        Initialize the SQL event store.

        Args:
            db_path: Path to SQLite database file
        """
        self.db_path = Path(db_path)
        self._create_tables()
        # print(f"[SQLEventStore] Database initialized at: {self.db_path.absolute()}")

    @contextmanager
    def _get_connection(self):
        """
        Context manager for database connections.

        WHY USE A CONTEXT MANAGER?
        - Ensures connections are always closed
        - Handles errors gracefully
        - Automatic commit on success, rollback on failure
        """
        conn = sqlite3.connect(self.db_path)
        # Enable foreign keys and return rows as dictionaries
        conn.row_factory = sqlite3.Row # converts the plain tuple to, in this case a dictionary
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    def _create_tables(self):
        """
        Create the events table if it doesn't exist.

        Common data types:
        - INTEGER: Whole numbers
        - TEXT: Strings
        - REAL: Floating point numbers
        - BLOB: Binary data

        Common constraints:
        - PRIMARY KEY: Unique identifier for each row
        - NOT NULL: Column cannot be empty
        - UNIQUE: No duplicate values allowed
        - DEFAULT: Default value if none provided

        IF NOT EXISTS: Don't error if table already exists
        """
        create_events_table = """
        CREATE TABLE IF NOT EXISTS events (
            -- Auto-incrementing unique ID for each event
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            -- Type of event (e.g., 'ResourcesExtracted', 'ShipPurchased')
            event_type TEXT NOT NULL,

            -- When the event occurred
            timestamp TEXT NOT NULL,

            -- The complete event data as JSON
            -- This lets us store any event without changing the schema
            payload TEXT NOT NULL,

            -- When we inserted this record (for debugging)
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """

        # SQL LESSON: CREATE INDEX
        # ========================
        # Indexes speed up queries by creating a sorted lookup structure.
        # Think of it like an index in a book - you can find topics faster.
        #
        # CREATE INDEX index_name ON table_name(column_name);
        #
        # Create indexes on columns you frequently filter or sort by.
        # Trade-off: Indexes speed up reads but slow down writes.

        create_indexes = """
        -- Index for filtering by event type
        CREATE INDEX IF NOT EXISTS idx_event_type ON events(event_type);

        -- Index for sorting/filtering by timestamp
        CREATE INDEX IF NOT EXISTS idx_timestamp ON events(timestamp);
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(create_events_table)
            cursor.executescript(create_indexes)

    def append(self, event: GameEvent) -> int:
        """
        Append an event to the store.

        SQL LESSON: INSERT
        ==================
        INSERT adds a new row to a table:

        INSERT INTO table_name (column1, column2, ...)
        VALUES (value1, value2, ...);

        Using ? placeholders prevents SQL injection attacks.
        NEVER concatenate user input directly into SQL strings!

        BAD:  f"INSERT INTO events (event_id) VALUES ('{event.event_id}')"
        GOOD: "INSERT INTO events (event_id) VALUES (?)", (event.event_id,)

        Args:
            event: The GameEvent to store

        Returns:
            The database ID of the inserted event
        """
        insert_sql = """
        INSERT INTO events (event_id, event_type, timestamp, payload)
        VALUES (?, ?, ?, ?);
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(insert_sql, (
                event.event_id,
                event.event_type,
                event.timestamp.isoformat(),
                event.model_dump_json()
            ))
            event_db_id = cursor.lastrowid

        print(f"[SQLEventStore] Inserted event #{event_db_id}: {event.event_type}")
        return event_db_id

    def get_all_events(self) -> List[GameEvent]:
        """
        Retrieve all events in chronological order.

        SQL LESSON: SELECT
        ==================
        SELECT retrieves data from a table:

        SELECT column1, column2 FROM table_name;
        SELECT * FROM table_name;  -- All columns

        ORDER BY sorts results:
        - ASC (ascending, default): A-Z, 0-9, oldest-newest
        - DESC (descending): Z-A, 9-0, newest-oldest

        Returns:
            List of all GameEvents
        """
        select_sql = """
        SELECT payload FROM events
        ORDER BY timestamp ASC, id ASC;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql)
            rows = cursor.fetchall()

        return [event_adapter.validate_json(row['payload']) for row in rows]

    def get_events_by_type(self, event_type: str) -> List[GameEvent]:
        """
        Get all events of a specific type.

        SQL LESSON: WHERE
        =================
        WHERE filters which rows are returned:

        SELECT * FROM table_name WHERE condition;

        Common operators:
        - =, !=, <>, <, >, <=, >=  (comparisons)
        - LIKE 'pattern%'          (pattern matching)
        - IN (value1, value2)      (match any in list)
        - BETWEEN x AND y          (range)
        - IS NULL, IS NOT NULL     (null checks)

        Combine with AND, OR:
        WHERE col1 = 'x' AND col2 > 10
        WHERE col1 = 'x' OR col1 = 'y'

        Args:
            event_type: Event class name (e.g., 'ResourcesExtracted')

        Returns:
            List of matching GameEvents
        """
        select_sql = """
        SELECT payload FROM events
        WHERE event_type = ?
        ORDER BY timestamp ASC;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, (event_type,))
            rows = cursor.fetchall()

        return [event_adapter.validate_json(row['payload']) for row in rows]

    def get_events_since(self, since: datetime) -> List[GameEvent]:
        """
        Get events after a specific timestamp.

        SQL LESSON: Date Comparisons
        ============================
        SQLite stores dates as TEXT in ISO format (YYYY-MM-DDTHH:MM:SS).
        String comparison works because ISO format sorts correctly!

        '2024-01-15' > '2024-01-14' is TRUE

        Args:
            since: Only return events after this time

        Returns:
            List of events after the timestamp
        """
        select_sql = """
        SELECT payload FROM events
        WHERE timestamp > ?
        ORDER BY timestamp ASC;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, (since.isoformat(),))
            rows = cursor.fetchall()

        return [event_adapter.validate_json(row['payload']) for row in rows]

    def get_agent_data(self):
        """ get the agent data """
        select_sql = """ SELECT payload FROM events WHERE event_type = 'Agent'"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, )
            agent = cursor.fetchone()
            return agent


    def get_events_for_ship(self, ship_symbol: str) -> List[GameEvent]:
        """
        Get all events related to a specific ship.

        SQL LESSON: JSON Queries with LIKE
        ==================================
        SQLite has limited JSON support. For simple queries,
        we can use LIKE to search within JSON:

        WHERE payload LIKE '%"ship_symbol": "SHIP-1"%'

        For complex JSON queries, consider:
        - json_extract() function in SQLite
        - A separate index table for ship_symbol
        - PostgreSQL with native JSON support

        Args:
            ship_symbol: The ship to find events for

        Returns:
            Events involving this ship
        """
        # Using json_extract for more precise matching
        select_sql = """
        SELECT payload FROM events
        WHERE json_extract(payload, '$.ship_symbol') = ?
        ORDER BY timestamp ASC;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, (ship_symbol,))
            rows = cursor.fetchall()

        return [event_adapter.validate_json(row['payload']) for row in rows]

    def get_events_paginated(self, page: int = 1, page_size: int = 20) -> List[GameEvent]:
        """
        Get events with pagination.

        SQL LESSON: LIMIT and OFFSET
        ============================
        LIMIT restricts how many rows are returned.
        OFFSET skips a number of rows before returning.

        Page 1: LIMIT 20 OFFSET 0   (rows 1-20)
        Page 2: LIMIT 20 OFFSET 20  (rows 21-40)
        Page 3: LIMIT 20 OFFSET 40  (rows 41-60)

        Formula: OFFSET = (page - 1) * page_size

        Args:
            page: Page number (1-indexed)
            page_size: Events per page

        Returns:
            Events for the requested page
        """
        offset = (page - 1) * page_size

        select_sql = """
        SELECT payload FROM events
        ORDER BY timestamp DESC
        LIMIT ? OFFSET ?;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, (page_size, offset))
            rows = cursor.fetchall()

        return [event_adapter.validate_json(row['payload']) for row in rows]

    def count_events(self) -> int:
        """
        Count total number of events.

        SQL LESSON: COUNT Aggregate
        ===========================
        Aggregate functions compute a single value from multiple rows:

        COUNT(*) - Count all rows
        COUNT(column) - Count non-null values
        SUM(column) - Sum of values
        AVG(column) - Average
        MIN(column) - Minimum value
        MAX(column) - Maximum value

        Returns:
            Total number of events
        """
        select_sql = "SELECT COUNT(*) as total FROM events;"

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql)
            row = cursor.fetchone()

        return row['total']

    def get_event_stats(self) -> Dict[str, Any]:
        """
        Get statistics about stored events.

        SQL LESSON: GROUP BY
        ====================
        GROUP BY groups rows with the same values and lets you
        run aggregate functions on each group:

        SELECT event_type, COUNT(*)
        FROM events
        GROUP BY event_type;

        This returns one row per unique event_type with its count.

        Returns:
            Dictionary with event statistics
        """
        # Count by type
        count_by_type_sql = """
        SELECT event_type, COUNT(*) as count
        FROM events
        GROUP BY event_type
        ORDER BY count DESC;
        """

        # Get time range
        time_range_sql = """
        SELECT
            MIN(timestamp) as first_event,
            MAX(timestamp) as last_event,
            COUNT(*) as total_events
        FROM events;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Get counts by type
            cursor.execute(count_by_type_sql)
            type_counts = {row['event_type']: row['count'] for row in cursor.fetchall()}

            # Get time range
            cursor.execute(time_range_sql)
            row = cursor.fetchone()

        return {
            'total_events': row['total_events'],
            'first_event': row['first_event'],
            'last_event': row['last_event'],
            'events_by_type': type_counts
        }

    def get_mining_summary(self) -> Dict[str, int]:
        """
        Get total resources mined by type.

        SQL LESSON: JSON + Aggregation
        ==============================
        Combining json_extract with SUM to aggregate values
        from within JSON payloads:

        SELECT json_extract(payload, '$.resource'),
               SUM(json_extract(payload, '$.units_extracted'))
        FROM events
        WHERE event_type = 'ResourcesExtracted'
        GROUP BY json_extract(payload, '$.resource');

        Returns:
            Dictionary of resource -> total units mined
        """
        select_sql = """
        SELECT
            json_extract(payload, '$.resource') as resource,
            SUM(json_extract(payload, '$.units_extracted')) as total_mined
        FROM events
        WHERE event_type = 'ResourcesExtracted'
        GROUP BY json_extract(payload, '$.resource');
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql)
            rows = cursor.fetchall()

        return {row['resource']: row['total_mined'] for row in rows}

    def get_credit_history(self) -> List[Dict[str, Any]]:
        """
        Get credit balance over time.

        SQL LESSON: Selecting Specific JSON Fields
        ==========================================
        Extract multiple fields from JSON for analysis:

        SELECT
            timestamp,
            json_extract(payload, '$.new_credits'),
            json_extract(payload, '$.reason')
        FROM events
        WHERE event_type = 'AgentCreditsChanged';

        Returns:
            List of credit changes with timestamp, amount, reason
        """
        select_sql = """
        SELECT
            timestamp,
            json_extract(payload, '$.new_credits') as credits,
            json_extract(payload, '$.delta') as delta,
            json_extract(payload, '$.reason') as reason
        FROM events
        WHERE event_type = 'AgentCreditsChanged'
        ORDER BY timestamp ASC;
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql)
            rows = cursor.fetchall()

        return [dict(row) for row in rows]

    def search_events(
        self,
        event_types: Optional[List[str]] = None,
        ship_symbol: Optional[str] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        limit: int = 100
    ) -> List[GameEvent]:
        """
        Flexible event search with multiple filters.

        SQL LESSON: Dynamic Query Building
        ==================================
        Build queries dynamically based on which filters are provided.
        Always use parameterized queries to prevent SQL injection.

        Args:
            event_types: List of event types to include
            ship_symbol: Filter to events for this ship
            since: Events after this time
            until: Events before this time
            limit: Maximum events to return

        Returns:
            Matching events
        """
        conditions = []
        params = []

        if event_types:
            # IN clause with multiple placeholders
            placeholders = ','.join('?' * len(event_types))
            conditions.append(f"event_type IN ({placeholders})")
            params.extend(event_types)

        if ship_symbol:
            conditions.append("json_extract(payload, '$.ship_symbol') = ?")
            params.append(ship_symbol)

        if since:
            conditions.append("timestamp > ?")
            params.append(since.isoformat())

        if until:
            conditions.append("timestamp < ?")
            params.append(until.isoformat())

        # Build the WHERE clause
        where_clause = " AND ".join(conditions) if conditions else "1=1"

        select_sql = f"""
        SELECT payload FROM events
        WHERE {where_clause}
        ORDER BY timestamp ASC
        LIMIT ?;
        """
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, params)
            rows = cursor.fetchall()

        return [event_adapter.validate_json(row['payload']) for row in rows]

    def replay_events(self, handler, event_types: Optional[List[str]] = None):
        """
        Replay events through a handler function.

        This is the core of event sourcing - rebuild state by
        replaying all events in order.

        Args:
            handler: Function that takes an event and updates state
            event_types: Optional list of event types to replay
        """
        if event_types:
            events = []
            for event_type in event_types:
                events.extend(self.get_events_by_type(event_type))
            # Sort by timestamp
            events.sort(key=lambda e: e.timestamp)
        else:
            events = self.get_all_events()

        print(f"[SQLEventStore] Replaying {len(events)} events...")

        for event in events:
            handler(event)

        print("[SQLEventStore] Replay complete!")

    def clear(self):
        """
        Delete all events (use with caution!).

        SQL LESSON: DELETE
        ==================
        DELETE removes rows from a table:

        DELETE FROM table_name;           -- Delete ALL rows
        DELETE FROM table_name WHERE ...;  -- Delete matching rows

        WARNING: This is irreversible!
        """
        delete_sql = "DELETE FROM events;"

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(delete_sql)

        print("[SQLEventStore] All events deleted")

    def execute_raw_sql(self, sql: str, params: tuple = ()) -> List[Dict]:
        """
        Execute raw SQL for learning purposes.

        This lets you experiment with SQL directly!

        Args:
            sql: The SQL query to execute
            params: Parameters for the query (use ? placeholders)

        Returns:
            Query results as list of dictionaries
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)

            # For SELECT queries, return results
            if sql.strip().upper().startswith("SELECT"):
                return [dict(row) for row in cursor.fetchall()]
            else:
                return [{"rows_affected": cursor.rowcount}]





