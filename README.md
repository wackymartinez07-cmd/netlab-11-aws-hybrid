# Hybrid office: isolate the loss of one private service subnet

The office needs independent access to services in two private subnets. R1 forwards the 172.20.0.0/16 aggregate to R2. R2 represents cloud-side routing and sends the office /24 back via 10.11.250.1.

**Observed outcome.** PC1 loaded both distinct service markers. With R2 G0/1 down, the first HTTP request failed, the trace showed R2 dropping traffic for lack of a route, and the second service still answered. Both returned on recovery and reopen.

[AWS’s subnet guide](https://docs.aws.amazon.com/vpc/latest/userguide/configure-subnets.html) ties a subnet to one Availability Zone. Distinct simulated LANs let us test independent paths; they are not actual zones.

## Reading the topology

![PC1 and R1 are the office at left. R2 G0/1 leads to SRV1 (us-east-1a analogue), and G0/2 to SRV2 (us-east-1b analogue). Only the two service /24s are modeled as cloud subnets.](evidence/topology.png)

PC1 and R1 are the office at left. R2 G0/1 leads to SRV1 (us-east-1a analogue), and G0/2 to SRV2 (us-east-1b analogue). Only the two service /24s are modeled as cloud subnets.

G = GigabitEthernet; F = FastEthernet. Hosts use F0. The address table describes the checked-in intent.

| Device | IPv4 interfaces (CIDR) | Gateway |
|---|---|---|
| R1 | G0/0 10.11.250.1/30; G0/1 10.11.10.1/24 | — |
| R2 | G0/0 10.11.250.2/30; G0/1 172.20.10.1/24; G0/2 172.20.20.1/24 | — |
| PC1 | F0 10.11.10.11/24 | 10.11.10.1 |
| SRV1 | F0 172.20.10.10/24 | 172.20.10.1 |
| SRV2 | F0 172.20.20.10/24 | 172.20.20.1 |

| Endpoint | Peer | Cable |
|---|---|---|
| R1 G0/0 | R2 G0/0 | cross |
| R1 G0/1 | SW1 G0/1 | straight |
| SW1 F0/1 | PC1 F0 | straight |
| R2 G0/1 | SW2 G0/1 | straight |
| SW2 F0/1 | SRV1 F0 | straight |
| R2 G0/2 | SW3 G0/1 | straight |
| SW3 F0/1 | SRV2 F0 | straight |

## Rebuild offline

Use Python 3.11+, Git and [uv](https://docs.astral.sh/uv/guides/tools/) with Terraform 1.13.5 on PATH. Run from this repository. The first build downloads the isolated Python 3.13 / Ansible Core 2.19.5 tool environment if needed. The provider-free IPAM module reads the same intent and calculates prefixes with [cidrsubnet](https://developer.hashicorp.com/terraform/language/functions/cidrsubnet); the builder reads them through Terraform console. Ansible writes a native PTBuilder plan on localhost. It never connects to simulated devices.

```sh
set -e
python3 lab.py build
before=$(sha256sum build/plan.json)
python3 lab.py build  # localhost recap: changed=0
test "$before" = "$(sha256sum build/plan.json)"
python3 lab.py check build/plan.json
python3 -m unittest -q test_lab
sha256sum build/plan.json lab.pkt
```

Compare both hashes with [the captured results](evidence/results.json). A failed build is not deployable. Editing `intent.json` changes the rendered design, not the included Packet Tracer snapshot; regenerate addresses in the probes if you renumber it.

## AWS comparison — offline only

The same IPAM module feeds the simulated network and the VPC design. Two private subnets in different zones share a route table. Only the office /24 points at the attached [virtual private gateway](https://docs.aws.amazon.com/vpn/latest/s2svpn/SetUpVPNConnections.html); there is no internet default route, NAT gateway, VPN connection or customer gateway. No tunnel is established.

```sh
export AWS_EC2_METADATA_DISABLED=true
terraform -chdir=aws init -backend=false -input=false
terraform -chdir=aws validate
terraform -chdir=aws test -filter=tests/routes.tftest.hcl
```

Use an environment without AWS credentials. The test runs a mock provider in plan mode, with fixed computed IDs so it can compare resource references. It passed the subnet, association and gateway assertions; it does not test AWS connectivity. Do not run a live plan or apply.

## Replay in Packet Tracer

Use Packet Tracer 9.0.1.0858 with the [PTBuilder MCP](https://github.com/mats2208/mcp-packet-tracer). The blocks below show tool names and JSON arguments, not shell commands. To inspect the saved network, open `lab.pkt` in a dedicated session, run `pt_fast_forward {}` in Realtime and skip directly to the baseline probes. Do **not** reconfigure the saved network first.

1. Before building from scratch, check `pt_bridge_status`, `pt_query_topology`, `pt_project_metadata`, `pt_canvas_info` and the visible canvas. Use a dedicated blank project; preserve it with `pt_save_project` in a new directory, overwrite disabled. Never replace someone else's work. Deploy one lab at a time.
2. Set `plan_json` to the complete UTF-8 **string** read from `build/plan.json`. Pass that same argument to `pt_validate_plan`, then `pt_generate_configs` and finally `pt_live_deploy`. Stop on errors, rejected commands or mismatched counts (8 devices, 7 links). Advance time with `pt_fast_forward {}`. On failure correct the input and rebuild from the clean baseline, not a partial deployment.
3. Set up the services below only after a new deployment.

```text
pt_server_http {"device":"SRV1","enable":true,"pages":{"index.html":"<html><body>netlab-11-SRV1</body></html>"}}
pt_server_http {"device":"SRV2","enable":true,"pages":{"index.html":"<html><body>netlab-11-SRV2</body></html>"}}
```

4. Compare `pt_export_topology {}` with the port table, `pt_diff` with that same `plan_json`, and `pt_health_check {}` with the recorded checks. Ignore only the implicit power object and unnumbered layer-2 ports. Expect no duplicate IPs or failed physical links.

### Baseline probes

```text
pt_read_routes {"device":"R1"}
pt_read_routes {"device":"R2"}
pt_verify_connectivity {"from_device":"PC1","to_ip":"172.20.10.10"}
pt_web_browser {"device":"PC1","url":"http://172.20.10.10","timeout":10}
pt_verify_connectivity {"from_device":"PC1","to_ip":"172.20.20.10"}
pt_web_browser {"device":"PC1","url":"http://172.20.20.10","timeout":10}
```

Verify the connected routes on R2, the office return route and R1’s aggregate. During the fault, require a failed request and the missing 172.20.10.0/24 route alongside a successful second request. Return the simulation to Realtime after tracing.

### Fail and recover

Run the fault commands below, advancing simulated time with `pt_fast_forward {}` after shutdown until the indicated state is visible. Use the recovery block even if a probe fails. Do not save during the outage.

```text
pt_cli {"device":"R2","commands":["enable","configure terminal","interface GigabitEthernet0/1","shutdown","exit","end"]}
pt_cli {"device":"R2","commands":["enable","show ip interface brief"]}
pt_read_routes {"device":"R2"}
pt_verify_connectivity {"from_device":"PC1","to_ip":"172.20.10.10"}
pt_web_browser {"device":"PC1","url":"http://172.20.10.10","timeout":4}
pt_verify_connectivity {"from_device":"PC1","to_ip":"172.20.20.10"}
pt_web_browser {"device":"PC1","url":"http://172.20.20.10","timeout":4}
pt_send_pdu {"source":"PC1","destination":"SRV1","simulation":true,"steps":18}
pt_simulation_mode {"on":false}
```

Restore in a finally block, advance time again and repeat the normal checks:

```text
pt_cli {"device":"R2","commands":["enable","configure terminal","interface GigabitEthernet0/1","no shutdown","exit","end"]}
pt_cli {"device":"R2","commands":["enable","show ip interface brief"]}
pt_read_routes {"device":"R1"}
pt_read_routes {"device":"R2"}
pt_verify_connectivity {"from_device":"PC1","to_ip":"172.20.10.10"}
pt_web_browser {"device":"PC1","url":"http://172.20.10.10","timeout":4}
pt_verify_connectivity {"from_device":"PC1","to_ip":"172.20.20.10"}
pt_web_browser {"device":"PC1","url":"http://172.20.20.10","timeout":4}
```

### Rebuild the editable diagram

The saved project already contains the office story, two zone columns and the service-path comparison. On a **fresh deployment only**, load [presentation.json](presentation.json). Pass its `description` to `pt_project_metadata`, then pass each object in `notes` directly to `pt_add_note` in order. Keep the HTML intact. The labels are not AWS resources. Update them if you change the zones or CIDRs.

Layout inspiration: [AWS’s regional subnet diagram](https://docs.aws.amazon.com/images/vpc/latest/userguide/images/subnet-diagram.png). Only the private subnet columns apply to this simulation.

### Persistence and scope

After all normal checks pass, call `pt_cli` with `commands=["enable","write memory"]` on R1, R2, SW1, SW2, SW3. Require IOS confirmation. Save with `pt_save_project(filename="lab.pkt", directory=<new absolute directory>, overwrite=false)`, check its nonzero size, then `pt_open_project(path=<absolute saved file>)`. Advance time, repeat the inventory and normal probes without setup, and capture `pt_screenshot(filename="netlab-11-aws-hybrid")`. Verify project identity before restoring the clean baseline.

[Evidence by phase](evidence/results.json) includes the observed HTTP bodies, control-plane readings and artifact hashes. A tool success flag alone is not an application test. Packet Tracer does not implement this VPC, real VPN encryption, AWS zone failure or automatic application failover. A surviving service is reachable at its own address.
