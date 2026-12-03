# Custom SELinux modules

Ship **source** `.te` files here (not only compiled `.pp`).

Workflow:

1. Deploy with SELinux Enforcing; reproduce AVC denials.
2. Review `ausearch -m avc -ts recent` and generate candidates with `audit2allow`.
3. Hand-review and minimize the policy; commit the `.te` here.
4. Add the module to inventory `selinux_modules` for the affected host/group.
5. Document justification in `docs/CIS-DEVIATIONS.md`.

Placeholder modules are intentionally omitted until lab AVCs are collected.
