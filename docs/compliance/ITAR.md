# ITAR

Software is not "ITAR compliant". Compliance is what your organization does with technical data ([22 CFR 120-130](https://www.ecfr.gov/current/title-22/chapter-I/subchapter-M)).

Don't put technical data in DevOpsLedger unless you've decided it belongs there. Titles, descriptions, webhook payloads and plan attributes are stored as sent, apart from values marked or named as secrets.

If it might hold ITAR data:

- Self-host in a location and on a cloud region your export counsel approves.
- Limit every account, including admins and support, to authorized persons. The app does not check nationality.
- Keep backups, exports and logs under the same rules.
- Leave outbound integrations off.

This is not legal advice.
