# Shavtzak Test Plan — Pre-Production Checklist

## Overview
Comprehensive test suite covering all app functionality.
Run with: `cd shavtzak && python -m pytest tests/ -v`

---

## 1. Models & Data Integrity
- [ ] User: password hashing, is_admin property, unique constraint per mahlaka
- [ ] Soldier: full_name property, default flags, soft-delete
- [ ] Post: excluded_roles JSON property (get/set), total_soldiers_required for guard vs patrol
- [ ] MahlakaConfig: get_config auto-creates with defaults, reset to defaults
- [ ] Role: seed_default_roles, get_role_labels, get_role_map logic (sambatz exclusion)
- [ ] Shift: is_night_shift property, standby linking via source_shift_id
- [ ] ShiftAssignment: unique (shift_id, soldier_id) constraint

## 2. Authentication & Authorization
- [ ] Login with correct credentials → redirect to /schedule
- [ ] Login with wrong password → error flash
- [ ] Login with remember-me sets cookie
- [ ] Logout clears session
- [ ] Unauthenticated → redirect to /auth/login
- [ ] Viewer cannot access admin routes (403)
- [ ] Admin can access all routes

## 3. Soldier Management
- [ ] List soldiers (GET /soldiers/)
- [ ] Create soldier with all fields
- [ ] Edit soldier
- [ ] Soft-delete soldier (marks inactive, removes assignments)
- [ ] Add constraint → removes conflicting future assignments
- [ ] Delete constraint
- [ ] Add home leave → sets is_at_home
- [ ] End home leave early
- [ ] Delete home leave
- [ ] Quick-block creates date-range constraint

## 4. Post Management
- [ ] List posts (GET /posts/)
- [ ] Create guard post
- [ ] Create patrol post with role requirements
- [ ] Edit post (update soldiers_required, duration, excluded_roles)
- [ ] Delete post (soft-delete + removes shifts/assignments)
- [ ] Excluded roles saved/loaded correctly

## 5. Shift Templates
- [ ] Create template for multiple days
- [ ] Edit template times
- [ ] Edit template times with apply_all_post (bulk update)
- [ ] Delete (deactivate) template

## 6. Schedule Operations
- [ ] Generate shifts for a week (creates correct number based on duration)
- [ ] Generate is idempotent (doesn't duplicate)
- [ ] Generate creates standby for patrol posts with generates_standby=True
- [ ] Clear week deletes all shifts + assignments
- [ ] Auto-assign calls V2 engine, creates draft snapshot
- [ ] Approve draft clears pending_approval flag
- [ ] Reject draft restores pre-assign state

## 7. V2 Assignment Engine (Core Business Logic)
- [ ] Rule 1: No overlap — soldier not in two shifts at same time
- [ ] Rule 2: Minimum rest — enforces configurable rest hours
- [ ] Rule 2b: Fallback rest — below fallback_rest = hard skip
- [ ] Rule 3: Post exclusion — excluded roles cannot be assigned
- [ ] Rule 4: Fairness window — spreads shifts across days
- [ ] Rule 5: Constraints — blocked soldiers skipped
- [ ] Rule 5b: Home leave — blocks shift start during leave
- [ ] Rule 6: Driver reservation — drivers reserved for driver slots
- [ ] Rule 7: Standby as rest — configurable rest measurement
- [ ] Rule 8: Coverage pass — fills empty shifts ignoring rest
- [ ] Patrol → standby mirroring (assignments copied)
- [ ] Restricted-to-post soldiers get priority
- [ ] Locked shifts skipped
- [ ] Past shifts skipped
- [ ] Post/date/time filters work

## 8. API Endpoints
- [ ] GET /api/soldiers → JSON list
- [ ] PATCH /api/soldiers/:id/availability → toggles
- [ ] PATCH /api/soldiers/:id/at-home → creates/ends leave
- [ ] GET /api/shifts/:id/available-soldiers → excludes already-assigned
- [ ] POST /api/assignments → creates, rejects if full
- [ ] DELETE /api/assignments/:id → removes
- [ ] POST /api/assignments/swap → swaps two soldiers
- [ ] PATCH /api/shifts/:id/lock → toggles
- [ ] POST /api/shifts/:id/sync-standby → copies from patrol
- [ ] DELETE /api/shifts/bulk → deletes shifts + linked standby
- [ ] PATCH /api/shifts/bulk/lock → bulk lock/unlock
- [ ] PATCH /api/shifts/bulk/times → updates start/end
- [ ] DELETE /api/shifts/bulk/assignments → clears assignments
- [ ] POST /api/soldiers/bulk/send-home → sends home, removes assignments
- [ ] POST /api/soldiers/bulk/return-home → ends active leaves
- [ ] GET /api/shifts/:id/assignments/:sid/explain → diagnostics

## 9. Validations & Settings
- [ ] Dashboard loads with all checks
- [ ] Save settings updates MahlakaConfig
- [ ] Reset settings restores defaults
- [ ] Add role
- [ ] Delete role (blocked if soldiers use it)

## 10. Snapshots
- [ ] Week snapshot save captures shifts + assignments
- [ ] Week snapshot restore recreates exact state
- [ ] DB snapshot create serializes all tables
- [ ] DB snapshot restore recreates all data

## 11. Multi-tenancy
- [ ] Tenant filter auto-applies to queries
- [ ] New objects auto-get mahlaka_id
- [ ] Users in mahlaka A cannot see mahlaka B data

## 12. Edge Cases
- [ ] Zero available soldiers → engine returns 0 assigned
- [ ] All soldiers blocked → shift stays unassigned
- [ ] Overnight shift (22:00-06:00) is_night_shift = True
- [ ] Military day boundary (post-midnight = previous day)
- [ ] Duplicate assignment prevention (savepoint dedup)
- [ ] Overfill prevention (capacity check)
