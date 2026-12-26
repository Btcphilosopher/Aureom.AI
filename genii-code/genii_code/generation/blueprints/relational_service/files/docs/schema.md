# Schema

```mermaid
@{erd}
```
#% for t in tables

## @{t.name}

| Column | Type | Rules |
|---|---|---|
#% for c in t.fields
| `@{c.name}` | @{c.sql} | @{c.rules} |
#% endfor
#% endfor

Every table also has `id` and `created_at`.
#% if assumptions

## Assumptions

#% for a in assumptions
- @{a}
#% endfor
#% endif
