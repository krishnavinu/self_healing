# Inject a fault into one catalog replica and print the healer's reaction.
$ErrorActionPreference = "Stop"

Write-Host "Injecting errors into catalog-1"
Invoke-RestMethod -Method Post -Uri http://localhost:18001/admin/fault -ContentType "application/json" -Body '{"mode":"errors"}'

Write-Host "Waiting for the healer"
Start-Sleep -Seconds 8
Invoke-RestMethod -Uri http://localhost:8090/actions | ConvertTo-Json -Depth 6

Write-Host "Calling the gateway"
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/catalog/work | ConvertTo-Json
