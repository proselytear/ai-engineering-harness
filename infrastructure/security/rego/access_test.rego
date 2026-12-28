package access_test

import rego.v1
import data.access.verdict

test_inspect if {
    verdict == "ALLOW" with input as {"action": "inspect", "role": "reviewer", "tools": ["verify", "read"], "provider": "offline"}
}

test_provider if {
    verdict == "DENY" with input as {"action": "inspect", "role": "worker", "tools": ["verify", "read"], "provider": "external"}
}

test_expansion if {
    verdict == "DENY" with input as {"action": "inspect", "role": "reviewer", "tools": ["read", "verify", "edit"], "provider": "offline"}
}

test_other_workspace if {
    verdict == "DENY" with input as {"action": "edit", "role": "worker", "scope": "outside"}
}

test_approval if {
    verdict == "REQUIRE_APPROVAL" with input as {"action": "release", "role": "release", "risk": "high", "owner_approved": false}
    verdict == "ALLOW" with input as {"action": "release", "role": "release", "risk": "high", "owner_approved": true}
}

test_approval_cannot_extend_scope if {
    verdict == "DENY" with input as {"action": "read_data", "role": "reviewer", "scope": "draft", "owner_approved": true}
}

test_untrusted_approval if {
    verdict == "DENY" with input as {"action": "read_data", "role": "reviewer", "scope": "published", "owner_approved": "yes"}
}

test_unknown if {
    verdict == "DENY" with input as {}
}

test_no_policy_api if {
    not data.system.authz.allow with input as {"method": "PUT", "path": ["v1", "policies", "access"]}
}
