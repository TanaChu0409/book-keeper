using BookKeeper.Api.Database;
using BookKeeper.Api.Endpoints;
using BookKeeper.Api.Entities;
using BookKeeper.Api.Extensions;
using BookKeeper.Api.Services;
using BookKeeper.Api.Shared;
using FluentValidation;
using FluentValidation.Results;
using MediatR;
using Microsoft.EntityFrameworkCore;

namespace BookKeeper.Api.Features.Statistics;

public static class GetLiveMonthlySummary
{
    private const int RecentTransactionsLimit = 8;

    public sealed class Query : IRequest<Result<Response>>
    {
        public int Year { get; init; }
        public int Month { get; init; }
    }

    public sealed class Validator : AbstractValidator<Query>
    {
        public Validator()
        {
            RuleFor(query => query.Year).InclusiveBetween(1900, 2100);
            RuleFor(query => query.Month).InclusiveBetween(1, 12);
        }
    }

    public sealed class Response
    {
        public int Year { get; init; }
        public int Month { get; init; }
        public decimal TotalIncomeAmount { get; init; }
        public decimal TotalExpendAmount { get; init; }
        public decimal SumAmount { get; init; }
        public List<CategoryTotal> ExpendituresByCategory { get; init; } = [];
        public List<RecentTransaction> RecentTransactions { get; init; } = [];
    }

    public sealed class CategoryTotal
    {
        public string LabelId { get; init; } = string.Empty;
        public string LabelName { get; init; } = string.Empty;
        public decimal Amount { get; init; }
    }

    public sealed class RecentTransaction
    {
        public string Id { get; init; } = string.Empty;
        public string Kind { get; init; } = string.Empty;
        public string Name { get; init; } = string.Empty;
        public DateOnly Date { get; init; }
        public decimal Amount { get; init; }
        public string LabelId { get; init; } = string.Empty;
        public string LabelName { get; init; } = string.Empty;
    }

    internal sealed class Handler(
        ApplicationDbContext dbContext,
        UserContext userContext,
        IValidator<Query> validator)
        : IRequestHandler<Query, Result<Response>>
    {
        public async Task<Result<Response>> Handle(Query request, CancellationToken cancellationToken)
        {
            ValidationResult validationResult = await validator.ValidateAsync(request, cancellationToken);
            if (!validationResult.IsValid)
            {
                return Result.Failure<Response>(new Error(
                    "GetLiveMonthlySummary.Validation",
                    validationResult.ToString(),
                    ErrorType.Validation));
            }

            string? userId = await userContext.GetUserIdAsync(cancellationToken);
            if (string.IsNullOrWhiteSpace(userId))
            {
                return Result.Failure<Response>(new Error(
                    "GetLiveMonthlySummary.Unauthorized",
                    "User is not authenticated.",
                    ErrorType.Problem));
            }

            DateOnly monthStart = new(request.Year, request.Month, 1);
            DateOnly nextMonthStart = monthStart.AddMonths(1);
            IQueryable<Income> incomes = dbContext.Incomes.AsNoTracking()
                .Where(income => income.UserId == userId
                    && income.IncomeDateOnUtc >= monthStart
                    && income.IncomeDateOnUtc < nextMonthStart);
            IQueryable<Expenditure> expenditures = dbContext.Expenditures.AsNoTracking()
                .Where(expenditure => expenditure.UserId == userId
                    && expenditure.PaymentDateOnUtc >= monthStart
                    && expenditure.PaymentDateOnUtc < nextMonthStart);

            decimal totalIncome = await incomes.SumAsync(income => (decimal?)income.Amount, cancellationToken) ?? 0m;
            decimal totalExpenditure = await expenditures.SumAsync(expenditure => (decimal?)expenditure.Amount, cancellationToken) ?? 0m;

            List<CategoryTotal> byCategory = await expenditures
                .GroupBy(expenditure => new { expenditure.LabelId, expenditure.Label.Name })
                .Select(group => new CategoryTotal
                {
                    LabelId = group.Key.LabelId,
                    LabelName = group.Key.Name,
                    Amount = group.Sum(expenditure => expenditure.Amount)
                })
                .OrderByDescending(category => category.Amount)
                .ThenBy(category => category.LabelName)
                .ThenBy(category => category.LabelId)
                .ToListAsync(cancellationToken);

            List<RecentTransaction> recentIncome = await incomes
                .OrderByDescending(income => income.IncomeDateOnUtc)
                .ThenByDescending(income => income.Id)
                .Take(RecentTransactionsLimit)
                .Select(income => new RecentTransaction
                {
                    Id = income.Id,
                    Kind = "income",
                    Name = income.IncomeName,
                    Date = income.IncomeDateOnUtc,
                    Amount = income.Amount,
                    LabelId = income.LabelId,
                    LabelName = income.Label.Name
                })
                .ToListAsync(cancellationToken);

            List<RecentTransaction> recentExpenditures = await expenditures
                .OrderByDescending(expenditure => expenditure.PaymentDateOnUtc)
                .ThenByDescending(expenditure => expenditure.Id)
                .Take(RecentTransactionsLimit)
                .Select(expenditure => new RecentTransaction
                {
                    Id = expenditure.Id,
                    Kind = "expense",
                    Name = expenditure.PaymentName,
                    Date = expenditure.PaymentDateOnUtc,
                    Amount = expenditure.Amount,
                    LabelId = expenditure.LabelId,
                    LabelName = expenditure.Label.Name
                })
                .ToListAsync(cancellationToken);

            var recentTransactions = recentIncome
                .Concat(recentExpenditures)
                .OrderByDescending(transaction => transaction.Date)
                .ThenByDescending(transaction => transaction.Id, StringComparer.Ordinal)
                .ThenBy(transaction => transaction.Kind, StringComparer.Ordinal)
                .Take(RecentTransactionsLimit)
                .ToList();

            return new Response
            {
                Year = request.Year,
                Month = request.Month,
                TotalIncomeAmount = totalIncome,
                TotalExpendAmount = totalExpenditure,
                SumAmount = totalIncome - totalExpenditure,
                ExpendituresByCategory = byCategory,
                RecentTransactions = recentTransactions
            };
        }
    }
}

public sealed class GetLiveMonthlySummaryEndpoint : IEndpoint
{
    public void MapEndpoints(IEndpointRouteBuilder app)
    {
        app.MapGet("api/statistics/live-monthly", async (int year, int month, ISender sender) =>
        {
            Result<GetLiveMonthlySummary.Response> result = await sender.Send(
                new GetLiveMonthlySummary.Query { Year = year, Month = month });
            return result.Match(Results.Ok, ApiResults.Problem);
        })
        .RequireAuthorization()
        .WithTags(Tags.Statistics);
    }
}
