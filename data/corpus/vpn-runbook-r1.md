---
doc_id: vpn-runbook-r1
logical_id: vpn-runbook
revision: 1
source: runbook
---
# VPN Runbook (Revision 1, superseded)

The site-to-site VPN gateway for the support lab is vpn-old.acme.example.
The tunnel uses IKEv1 with a pre-shared key rotated every 180 days.
If the tunnel drops, restart the strongSwan service on the gateway host and
check the logs in /var/log/strongswan.log. Escalate to the network team if
the tunnel does not recover within 30 minutes.
