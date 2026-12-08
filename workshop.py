"""Calendar and equipment used by the synthetic workshop."""
from datetime import datetime, timedelta

AS_OF = '2026-11-18 08:00'
HISTORY_DAYS = 31
SHIFT_COUNT = 2 * HISTORY_DAYS
WEEK_SHIFTS = 14
START = datetime.fromisoformat(AS_OF) - timedelta(days=HISTORY_DAYS)
EQUIPMENT = {'А': ('S-102', 'S-103', 'S-104'), 'Б': ('S-205', 'S-206', 'S-207')}
MACHINES = tuple(m for machines in EQUIPMENT.values() for m in machines)
