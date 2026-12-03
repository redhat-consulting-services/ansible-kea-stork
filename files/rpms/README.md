# ISC RPMs (fetched, not committed)

ISC Kea and Stork RPMs for **aarch64** and **x86_64** go in this tree. They are not in git: download them on a connected host first (below). `SHA256SUMS` is tracked as the reference manifest for the pinned versions. Deploy uses a local `file://` yum repo built from the matching arch directory — no Cloudsmith (or other) network repo at deploy time.

Download / refresh (connected host):

```bash
python3 scripts/fetch_rpms.py
# or
ansible-playbook -i localhost, -c local playbooks/offline_bundle.yml
```

Pinned versions are documented in inventory `group_vars/all/main.yml` (`kea_rpm_nvr`, `stork_*_rpm_release`).
