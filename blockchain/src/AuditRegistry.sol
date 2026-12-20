// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";

contract AuditRegistry is AccessControl {
    bytes32 public constant AUDITOR_ROLE = keccak256("AUDITOR_ROLE");

    struct Proof {
        bytes32 eventId;
        bytes32 digest;
        address issuer;
    }

    mapping(bytes32 => Proof) private proofs;

    error InvalidRoleAccount();
    error InvalidProof();
    error ProofAlreadyExists(bytes32 alertId);
    error ProofNotFound(bytes32 alertId);

    event ProofAnchored(bytes32 indexed alertId, bytes32 indexed eventId, bytes32 digest, address indexed issuer);

    constructor(address admin, address auditor) {
        if (admin == address(0) || auditor == address(0)) revert InvalidRoleAccount();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(AUDITOR_ROLE, auditor);
    }

    function anchorProof(bytes32 alertId, bytes32 eventId, bytes32 digest) external onlyRole(AUDITOR_ROLE) {
        if (alertId == bytes32(0) || eventId == bytes32(0) || digest == bytes32(0)) revert InvalidProof();
        if (proofs[alertId].issuer != address(0)) revert ProofAlreadyExists(alertId);

        proofs[alertId] = Proof(eventId, digest, msg.sender);
        emit ProofAnchored(alertId, eventId, digest, msg.sender);
    }

    function getProof(bytes32 alertId) external view returns (Proof memory proof) {
        proof = proofs[alertId];
        if (proof.issuer == address(0)) revert ProofNotFound(alertId);
    }
}
