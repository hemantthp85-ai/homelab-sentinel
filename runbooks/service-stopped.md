# Windows Service Stopped

## Symptoms
- A Windows service that should start automatically is in Stopped state.
- "Service failed to start" errors in Event Viewer.
- Applications that depend on the service cannot connect.

## Likely causes
1. Service crashed on start and stopped itself.
2. A dependency service it relies on is not running.
3. Corrupted service binary or configuration.
4. Disk full preventing the service from writing logs.
5. Permission denied for the service logon account.

## Checks
1. Confirm status: `Get-Service -Name <name>`.
2. Check Application and System Event Logs for provider or message matching the service.
3. Verify dependencies: `Get-Service -Name <name> | Select-Object -ExpandProperty ServicesDependedOn`.
4. Check disk free space on C:.
5. Confirm the service binary still exists at the configured path.

## Fix
1. Try `Start-Service -Name <name>` and read the error message.
2. If a dependency is stopped, start the dependency first.
3. If disk is full, free space and retry.
4. If permission error, review the service logon account.
5. Read Service Control Manager entries in the Event Log for exact error codes.
