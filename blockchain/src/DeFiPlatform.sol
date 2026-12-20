// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

/// @notice Principal-only test lending and payments in the deployed DemoToken.
contract DeFiPlatform is AccessControl, ReentrancyGuard {
    using SafeERC20 for IERC20;

    enum LoanStatus {
        Active,
        Repaid
    }

    struct Loan {
        address borrower;
        uint256 principal;
        uint256 remainingDebt;
        LoanStatus status;
    }

    IERC20 public immutable token;
    uint256 public loanLimit;
    uint256 public nextLoanId = 1;
    mapping(uint256 => Loan) private loans;

    error InvalidConfiguration();
    error InvalidRecipient(address recipient);
    error InvalidAmount();
    error LoanLimitExceeded(uint256 amount, uint256 limit);
    error InsufficientLiquidity(uint256 available, uint256 requested);
    error UnknownLoan(uint256 loanId);
    error NotBorrower(uint256 loanId, address account);
    error LoanAlreadyRepaid(uint256 loanId);
    error RepaymentExceedsDebt(uint256 amount, uint256 remainingDebt);

    event Payment(address indexed actor, address indexed recipient, uint256 amount);
    event LoanIssued(address indexed actor, uint256 indexed loanId, uint256 amount);
    event LoanRepaid(address indexed actor, uint256 indexed loanId, uint256 amount, uint256 remainingDebt);
    event PoolFunded(address indexed funder, uint256 amount);
    event LoanLimitUpdated(uint256 previousLimit, uint256 newLimit);

    constructor(IERC20 demoToken, address admin, uint256 initialLoanLimit) {
        if (address(demoToken).code.length == 0 || admin == address(0)) revert InvalidConfiguration();
        token = demoToken;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _setLoanLimit(initialLoanLimit);
    }

    function setLoanLimit(uint256 newLimit) external onlyRole(DEFAULT_ADMIN_ROLE) {
        _setLoanLimit(newLimit);
    }

    function fundPool(uint256 amount) external nonReentrant {
        if (amount == 0) revert InvalidAmount();
        token.safeTransferFrom(msg.sender, address(this), amount);
        emit PoolFunded(msg.sender, amount);
    }

    function pay(address recipient, uint256 amount) external nonReentrant {
        if (amount == 0) revert InvalidAmount();
        if (recipient == address(0) || recipient == msg.sender || recipient == address(this)) {
            revert InvalidRecipient(recipient);
        }
        token.safeTransferFrom(msg.sender, recipient, amount);
        emit Payment(msg.sender, recipient, amount);
    }

    function requestLoan(uint256 amount) external nonReentrant returns (uint256 loanId) {
        if (amount == 0) revert InvalidAmount();
        if (amount > loanLimit) revert LoanLimitExceeded(amount, loanLimit);
        uint256 available = token.balanceOf(address(this));
        if (available < amount) revert InsufficientLiquidity(available, amount);

        loanId = nextLoanId++;
        loans[loanId] = Loan(msg.sender, amount, amount, LoanStatus.Active);
        token.safeTransfer(msg.sender, amount);
        emit LoanIssued(msg.sender, loanId, amount);
    }

    function repay(uint256 loanId, uint256 amount) external nonReentrant {
        Loan storage loan = _existingLoan(loanId);
        if (loan.borrower != msg.sender) revert NotBorrower(loanId, msg.sender);
        if (loan.status == LoanStatus.Repaid) revert LoanAlreadyRepaid(loanId);
        if (amount == 0) revert InvalidAmount();
        if (amount > loan.remainingDebt) revert RepaymentExceedsDebt(amount, loan.remainingDebt);

        uint256 remainingDebt = loan.remainingDebt - amount;
        loan.remainingDebt = remainingDebt;
        if (remainingDebt == 0) loan.status = LoanStatus.Repaid;
        token.safeTransferFrom(msg.sender, address(this), amount);
        emit LoanRepaid(msg.sender, loanId, amount, remainingDebt);
    }

    function getLoan(uint256 loanId) external view returns (Loan memory) {
        return _existingLoan(loanId);
    }

    function _existingLoan(uint256 loanId) private view returns (Loan storage loan) {
        loan = loans[loanId];
        if (loan.borrower == address(0)) revert UnknownLoan(loanId);
    }

    function _setLoanLimit(uint256 newLimit) private {
        if (newLimit == 0) revert InvalidAmount();
        emit LoanLimitUpdated(loanLimit, newLimit);
        loanLimit = newLimit;
    }
}
