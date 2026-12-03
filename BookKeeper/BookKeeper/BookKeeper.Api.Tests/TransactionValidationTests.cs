using BookKeeper.Api.Features.Expenditures;
using BookKeeper.Api.Features.Incomes;
using BookKeeper.Api.Features.Labels;
using FluentValidation.Results;
using Xunit;

namespace BookKeeper.Api.Tests;

public class TransactionValidationTests
{
    private static readonly DateOnly SampleDate = new(2026, 1, 15);

    [Theory]
    [InlineData(0)]
    [InlineData(-1)]
    [InlineData(-500)]
    public void CreateAndUpdateRejectNonPositiveAmounts(int amount)
    {
        AssertAmountError(new CreateIncome.Validator().Validate(new CreateIncome.Command
        {
            IncomeName = "Salary", Amount = amount, IncomeDateOnUtc = SampleDate, LabelId = "income-label"
        }));
        AssertAmountError(new UpdateIncome.Validator().Validate(new UpdateIncome.Command
        {
            IncomeId = "income-id", IncomeName = "Salary", Amount = amount, IncomeDateOnUtc = SampleDate, LabelId = "income-label"
        }));
        AssertAmountError(new CreateExpenditure.Validator().Validate(new CreateExpenditure.Command
        {
            PaymentName = "Train", Amount = amount, PaymentDateOnUtc = SampleDate, LabelId = "expense-label"
        }));
        AssertAmountError(new UpdateExpenditure.Validator().Validate(new UpdateExpenditure.Command
        {
            ExpenditureId = "expense-id", PaymentName = "Train", Amount = amount, PaymentDateOnUtc = SampleDate, LabelId = "expense-label"
        }));
    }

    [Theory]
    [InlineData(1)]
    [InlineData(42)]
    public void CreateAndUpdateAcceptPositiveWholeAmounts(int amount)
    {
        Assert.True(new CreateIncome.Validator().Validate(new CreateIncome.Command
        {
            IncomeName = "Salary", Amount = amount, IncomeDateOnUtc = SampleDate, LabelId = "income-label"
        }).IsValid);
        Assert.True(new UpdateIncome.Validator().Validate(new UpdateIncome.Command
        {
            IncomeId = "income-id", IncomeName = "Salary", Amount = amount, IncomeDateOnUtc = SampleDate, LabelId = "income-label"
        }).IsValid);
        Assert.True(new CreateExpenditure.Validator().Validate(new CreateExpenditure.Command
        {
            PaymentName = "Train", Amount = amount, PaymentDateOnUtc = SampleDate, LabelId = "expense-label"
        }).IsValid);
        Assert.True(new UpdateExpenditure.Validator().Validate(new UpdateExpenditure.Command
        {
            ExpenditureId = "expense-id", PaymentName = "Train", Amount = amount, PaymentDateOnUtc = SampleDate, LabelId = "expense-label"
        }).IsValid);
    }

    [Fact]
    public void UpdateRequiresIdNameDateAndLabel()
    {
        ValidationResult income = new UpdateIncome.Validator().Validate(new UpdateIncome.Command { Amount = 1m });
        Assert.Contains(income.Errors, error => error.PropertyName == nameof(UpdateIncome.Command.IncomeId));
        Assert.Contains(income.Errors, error => error.PropertyName == nameof(UpdateIncome.Command.IncomeName));
        Assert.Contains(income.Errors, error => error.PropertyName == nameof(UpdateIncome.Command.IncomeDateOnUtc));
        Assert.Contains(income.Errors, error => error.PropertyName == nameof(UpdateIncome.Command.LabelId));

        ValidationResult expense = new UpdateExpenditure.Validator().Validate(new UpdateExpenditure.Command { Amount = 1m });
        Assert.Contains(expense.Errors, error => error.PropertyName == nameof(UpdateExpenditure.Command.ExpenditureId));
        Assert.Contains(expense.Errors, error => error.PropertyName == nameof(UpdateExpenditure.Command.PaymentName));
        Assert.Contains(expense.Errors, error => error.PropertyName == nameof(UpdateExpenditure.Command.PaymentDateOnUtc));
        Assert.Contains(expense.Errors, error => error.PropertyName == nameof(UpdateExpenditure.Command.LabelId));
    }

    [Theory]
    [InlineData(0, false)]
    [InlineData(1, true)]
    [InlineData(500, true)]
    [InlineData(501, false)]
    public void LabelNameMustBeWithinLengthLimits(int length, bool expected)
    {
        bool isValid = new CreateLabel.Validator().Validate(new CreateLabel.Command
        {
            Name = new string('x', length)
        }).IsValid;

        Assert.Equal(expected, isValid);
    }

    private static void AssertAmountError(ValidationResult result) =>
        Assert.Equal("Amount", Assert.Single(result.Errors).PropertyName);
}
