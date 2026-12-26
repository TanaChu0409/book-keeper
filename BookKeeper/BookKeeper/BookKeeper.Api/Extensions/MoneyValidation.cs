using FluentValidation;

namespace BookKeeper.Api.Extensions;

internal static class MoneyValidation
{
    public static IRuleBuilderOptions<T, decimal> WholeTwdAmount<T>(this IRuleBuilder<T, decimal> rule) =>
        rule.InclusiveBetween(1m, 999_999_999_999_999_999m)
            .Must(amount => amount == decimal.Truncate(amount))
            .WithMessage("Amount must be a whole TWD amount.");
}
