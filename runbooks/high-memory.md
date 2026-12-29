# High Memory Usage

## Symptoms
- Memory usage above 90%.
- System becomes slow (paging to disk).
- Applications crash with out-of-memory errors.

## Likely causes
1. Memory leak in a long-running process.
2. Too many browser tabs or user sessions.
3. Database server configured to use most RAM.
4. A single process grew unexpectedly.

## Checks
1. Top memory consumers: `Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 10`.
2. Check if a process memory is monotonically growing.
3. Check Windows page file usage.
4. Check for memory dump files.

## Fix
1. For memory leaks: restart the leaking process and investigate.
2. For database: reduce cache/buffer pool sizes.
3. For browser: close tabs.
4. For systemic pressure: add RAM or reduce concurrent load.
