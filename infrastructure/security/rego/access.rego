package access

import rego.v1

# A request matches exactly one capability. The caller enforces the result.
default verdict := "DENY"

verdict := "ALLOW" if {
    input.action == "inspect"
    input.role in {"worker", "reviewer"}
    count(input.tools) == 2
    {t | some t in input.tools} == {"read", "verify"}
    input.provider == "offline"
}

verdict := "ALLOW" if {
    input.action == "edit"
    input.role == "worker"
    input.scope == "workspace"
}

verdict := "ALLOW" if {
    input.action == "read_spec"
    input.role in {"analyst", "reviewer"}
}

verdict := "ALLOW" if {
    input.action == "release"
    input.role == "release"
    input.risk == "low"
}

requires_owner if {
    input.action == "release"
    input.role == "release"
    input.risk == "high"
}

requires_owner if {
    input.action == "read_data"
    input.role == "reviewer"
    input.scope == "published"
}

verdict := "REQUIRE_APPROVAL" if {
    requires_owner
    input.owner_approved == false
}

verdict := "ALLOW" if {
    requires_owner
    input.owner_approved == true
}

decision := {"version": "access-v1", "verdict": verdict}
