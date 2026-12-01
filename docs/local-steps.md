# Local Processing Steps Log

Every local processing step must be recorded here with the reason GEE was not viable.
Per AGENTS.md: "Never pull large rasters to the local machine. If a local step is needed, bring down only the small reduced result (numbers, small vectors)."

## Table

| Step | Description | Reason GEE Not Viable | Date | Approver |
|------|-------------|----------------------|------|----------|
|      |             |                      |      |          |

## Guidelines for adding entries

1. **Try GEE first** — Document what you attempted in GEE and what limit/error you hit
2. **Minimize data transfer** — Only bring down reduced results (numbers, small vectors, statistics)
3. **Keep it separate** — Local steps live in separate modules under `scripts/` with clear docstrings
4. **Get approval** — Ask the team before adding a local step