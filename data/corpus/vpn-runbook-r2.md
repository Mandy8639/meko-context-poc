---
doc_id: vpn-runbook-r2
logical_id: vpn-runbook
revision: 2
supersedes: vpn-runbook-r1
source: runbook
---
# VPN Runbook (Revision 2, current)

The site-to-site VPN gateway for the support lab is vpn2.acme.example.
The tunnel uses IKEv2 with certificate authentication; pre-shared keys are
no longer used. If the tunnel drops, check the gateway status page first,
then restart the charon daemon. Escalate to the network team if the tunnel
does not recover within 15 minutes.
