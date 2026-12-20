// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {Test} from "forge-std/Test.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {IERC20Errors} from "@openzeppelin/contracts/interfaces/draft-IERC6093.sol";
import {DemoToken} from "../src/DemoToken.sol";
import {DeFiPlatform} from "../src/DeFiPlatform.sol";
import {AuditRegistry} from "../src/AuditRegistry.sol";

contract DemoTokenTest is Test {
    DemoToken private token;
    address private minter = makeAddr("minter");
    address private wallet = makeAddr("wallet");

    function setUp() public {
        token = new DemoToken(address(this), minter);
    }

    function testTokenIdentityAndExactMint() public {
        assertEq(token.name(), "DUSD");
        assertEq(token.symbol(), "DUSD");
        assertEq(token.decimals(), 18);
        vm.prank(minter);
        token.mint(wallet, 1 ether + 1);
        assertEq(token.balanceOf(wallet), 1 ether + 1);
        assertEq(token.totalSupply(), 1 ether + 1);
    }

    function testMintRequiresRoleAndAdminCanRevoke() public {
        bytes32 role = token.MINTER_ROLE();
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, address(this), role)
        );
        token.mint(wallet, 1);
        token.revokeRole(role, minter);
        vm.prank(minter);
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, minter, role));
        token.mint(wallet, 1);
    }

    function testRejectsInvalidMint() public {
        vm.startPrank(minter);
        vm.expectRevert(DemoToken.InvalidAmount.selector);
        token.mint(wallet, 0);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InvalidReceiver.selector, address(0)));
        token.mint(address(0), 1);
        vm.stopPrank();
    }

    function testRejectsZeroRoleAccount() public {
        vm.expectRevert(DemoToken.InvalidRoleAccount.selector);
        new DemoToken(address(this), address(0));
    }
}

contract DeFiPlatformTest is Test {
    DemoToken private token;
    DeFiPlatform private platform;
    address private alice = makeAddr("alice");
    address private bob = makeAddr("bob");
    uint256 private constant POOL = 1_000 ether;
    uint256 private constant LIMIT = 500 ether;

    function setUp() public {
        token = new DemoToken(address(this), address(this));
        platform = new DeFiPlatform(token, address(this), LIMIT);
        token.mint(address(this), POOL);
        token.approve(address(platform), POOL);
        platform.fundPool(POOL);
        token.mint(alice, 100 ether);
    }

    function testFundPoolTransfersAndEmits() public {
        token.mint(bob, 3 ether);
        vm.startPrank(bob);
        token.approve(address(platform), 3 ether);
        vm.expectEmit(true, false, false, true, address(platform));
        emit DeFiPlatform.PoolFunded(bob, 3 ether);
        platform.fundPool(3 ether);
        vm.stopPrank();
        assertEq(token.balanceOf(address(platform)), POOL + 3 ether);
        assertEq(token.balanceOf(bob), 0);
    }

    function testFundingRejectsZeroAndMissingAllowance() public {
        vm.startPrank(alice);
        vm.expectRevert(DeFiPlatform.InvalidAmount.selector);
        platform.fundPool(0);
        vm.expectRevert(
            abi.encodeWithSelector(IERC20Errors.ERC20InsufficientAllowance.selector, address(platform), 0, 1)
        );
        platform.fundPool(1);
        vm.stopPrank();
        assertEq(token.balanceOf(address(platform)), POOL);
    }

    function testPaymentTransfersExactUnitsAndEmits() public {
        uint256 amount = 5 ether + 1;
        vm.startPrank(alice);
        token.approve(address(platform), amount);
        vm.expectEmit(true, true, false, true, address(platform));
        emit DeFiPlatform.Payment(alice, bob, amount);
        platform.pay(bob, amount);
        vm.stopPrank();
        assertEq(token.balanceOf(alice), 100 ether - amount);
        assertEq(token.balanceOf(bob), amount);
        assertEq(token.balanceOf(address(platform)), POOL);
    }

    function testPaymentRejectsMissingAllowance() public {
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(IERC20Errors.ERC20InsufficientAllowance.selector, address(platform), 0, 1)
        );
        platform.pay(bob, 1);
    }

    function testPaymentRejectsInsufficientBalance() public {
        uint256 amount = 100 ether + 1;
        vm.startPrank(alice);
        token.approve(address(platform), amount);
        vm.expectRevert(
            abi.encodeWithSelector(IERC20Errors.ERC20InsufficientBalance.selector, alice, 100 ether, amount)
        );
        platform.pay(bob, amount);
        vm.stopPrank();
        assertEq(token.allowance(alice, address(platform)), amount);
        assertEq(token.balanceOf(bob), 0);
    }

    function testPaymentRejectsInvalidAmountAndRecipients() public {
        vm.startPrank(alice);
        vm.expectRevert(DeFiPlatform.InvalidAmount.selector);
        platform.pay(bob, 0);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.InvalidRecipient.selector, address(0)));
        platform.pay(address(0), 1);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.InvalidRecipient.selector, alice));
        platform.pay(alice, 1);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.InvalidRecipient.selector, address(platform)));
        platform.pay(address(platform), 1);
        vm.stopPrank();
    }

    function testLoanEmitsTransfersAndAssignsUniqueIds() public {
        vm.prank(alice);
        vm.expectEmit(true, true, false, true, address(platform));
        emit DeFiPlatform.LoanIssued(alice, 1, LIMIT);
        assertEq(platform.requestLoan(LIMIT), 1);
        vm.prank(bob);
        assertEq(platform.requestLoan(1), 2);
        DeFiPlatform.Loan memory loan = platform.getLoan(1);
        assertEq(loan.borrower, alice);
        assertEq(loan.principal, LIMIT);
        assertEq(loan.remainingDebt, LIMIT);
        assertEq(uint8(loan.status), uint8(DeFiPlatform.LoanStatus.Active));
        assertEq(token.balanceOf(alice), 100 ether + LIMIT);
        assertEq(token.balanceOf(bob), 1);
        assertEq(token.balanceOf(address(platform)), POOL - LIMIT - 1);
    }

    function testLoanRejectsZeroAndAboveLimit() public {
        vm.expectRevert(DeFiPlatform.InvalidAmount.selector);
        platform.requestLoan(0);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.LoanLimitExceeded.selector, LIMIT + 1, LIMIT));
        platform.requestLoan(LIMIT + 1);
        assertEq(platform.nextLoanId(), 1);
    }

    function testLoanRejectsInsufficientLiquidity() public {
        platform.requestLoan(LIMIT);
        platform.requestLoan(LIMIT);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.InsufficientLiquidity.selector, 0, 1));
        platform.requestLoan(1);
        assertEq(platform.nextLoanId(), 3);
    }

    function testOnlyAdminCanSetPositiveLoanLimit() public {
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, alice, bytes32(0))
        );
        platform.setLoanLimit(1);
        vm.expectRevert(DeFiPlatform.InvalidAmount.selector);
        platform.setLoanLimit(0);
        vm.expectEmit(false, false, false, true, address(platform));
        emit DeFiPlatform.LoanLimitUpdated(LIMIT, 1);
        platform.setLoanLimit(1);
        assertEq(platform.loanLimit(), 1);
    }

    function testFuzzPartialAndFullRepayment(uint256 amount, uint256 partialRepayment) public {
        amount = bound(amount, 2, LIMIT);
        partialRepayment = bound(partialRepayment, 1, amount - 1);
        vm.startPrank(alice);
        uint256 loanId = platform.requestLoan(amount);
        token.approve(address(platform), amount);
        uint256 remaining = amount - partialRepayment;
        vm.expectEmit(true, true, false, true, address(platform));
        emit DeFiPlatform.LoanRepaid(alice, loanId, partialRepayment, remaining);
        platform.repay(loanId, partialRepayment);
        DeFiPlatform.Loan memory loan = platform.getLoan(loanId);
        assertEq(loan.remainingDebt, remaining);
        assertEq(uint8(loan.status), uint8(DeFiPlatform.LoanStatus.Active));
        assertEq(token.balanceOf(address(platform)), POOL - remaining);
        vm.expectEmit(true, true, false, true, address(platform));
        emit DeFiPlatform.LoanRepaid(alice, loanId, remaining, 0);
        platform.repay(loanId, remaining);
        vm.stopPrank();

        loan = platform.getLoan(loanId);
        assertEq(loan.principal, amount);
        assertEq(loan.remainingDebt, 0);
        assertEq(uint8(loan.status), uint8(DeFiPlatform.LoanStatus.Repaid));
        assertEq(token.balanceOf(address(platform)), POOL);
        assertEq(token.balanceOf(alice), 100 ether);
    }

    function testRejectsUnknownLoanAndNonBorrower() public {
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.UnknownLoan.selector, 1));
        platform.repay(1, 1);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.UnknownLoan.selector, 1));
        platform.getLoan(1);
        vm.prank(alice);
        platform.requestLoan(2);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.NotBorrower.selector, 1, address(this)));
        platform.repay(1, 1);
    }

    function testRejectsZeroOverpaymentAndRepaidLoan() public {
        vm.startPrank(alice);
        platform.requestLoan(2);
        vm.expectRevert(DeFiPlatform.InvalidAmount.selector);
        platform.repay(1, 0);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.RepaymentExceedsDebt.selector, 3, 2));
        platform.repay(1, 3);
        token.approve(address(platform), 2);
        platform.repay(1, 2);
        vm.expectRevert(abi.encodeWithSelector(DeFiPlatform.LoanAlreadyRepaid.selector, 1));
        platform.repay(1, 1);
        vm.stopPrank();
    }

    function testRepaymentTransferFailurePreservesDebtAndPool() public {
        uint256 amount = 20 ether;
        vm.startPrank(alice);
        platform.requestLoan(amount);
        vm.expectRevert(
            abi.encodeWithSelector(IERC20Errors.ERC20InsufficientAllowance.selector, address(platform), 0, amount)
        );
        platform.repay(1, amount);
        token.transfer(bob, 120 ether);
        token.approve(address(platform), amount);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InsufficientBalance.selector, alice, 0, amount));
        platform.repay(1, amount);
        vm.stopPrank();
        DeFiPlatform.Loan memory loan = platform.getLoan(1);
        assertEq(loan.remainingDebt, amount);
        assertEq(uint8(loan.status), uint8(DeFiPlatform.LoanStatus.Active));
        assertEq(token.balanceOf(address(platform)), POOL - amount);
    }
}

contract AuditRegistryTest is Test {
    AuditRegistry private registry;
    address private auditor = makeAddr("auditor");
    bytes32 private constant ALERT = keccak256("alert");
    bytes32 private constant EVENT = keccak256("transaction event");
    bytes32 private immutable DIGEST = sha256("sample proof");

    function setUp() public {
        registry = new AuditRegistry(address(this), auditor);
    }

    function testAuditorAnchorsAndAnyoneReadsExactProof() public {
        vm.prank(auditor);
        vm.expectEmit(true, true, true, true, address(registry));
        emit AuditRegistry.ProofAnchored(ALERT, EVENT, DIGEST, auditor);
        registry.anchorProof(ALERT, EVENT, DIGEST);
        AuditRegistry.Proof memory proof = registry.getProof(ALERT);
        assertEq(proof.eventId, EVENT);
        assertEq(proof.digest, DIGEST);
        assertEq(proof.issuer, auditor);
    }

    function testAdminRequiresSeparateAuditorRoleToWrite() public {
        vm.expectRevert(
            abi.encodeWithSelector(
                IAccessControl.AccessControlUnauthorizedAccount.selector, address(this), registry.AUDITOR_ROLE()
            )
        );
        registry.anchorProof(ALERT, EVENT, DIGEST);
    }

    function testRejectsDuplicateAlertAndPreservesOriginal() public {
        vm.startPrank(auditor);
        registry.anchorProof(ALERT, EVENT, DIGEST);
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.ProofAlreadyExists.selector, ALERT));
        registry.anchorProof(ALERT, EVENT, bytes32(uint256(1)));
        vm.stopPrank();
        assertEq(registry.getProof(ALERT).digest, DIGEST);
    }

    function testRejectsZeroFields() public {
        vm.startPrank(auditor);
        vm.expectRevert(AuditRegistry.InvalidProof.selector);
        registry.anchorProof(0, EVENT, DIGEST);
        vm.expectRevert(AuditRegistry.InvalidProof.selector);
        registry.anchorProof(ALERT, 0, DIGEST);
        vm.expectRevert(AuditRegistry.InvalidProof.selector);
        registry.anchorProof(ALERT, EVENT, 0);
        vm.stopPrank();
    }

    function testUnknownProofReverts() public {
        vm.expectRevert(abi.encodeWithSelector(AuditRegistry.ProofNotFound.selector, ALERT));
        registry.getProof(ALERT);
    }
}
