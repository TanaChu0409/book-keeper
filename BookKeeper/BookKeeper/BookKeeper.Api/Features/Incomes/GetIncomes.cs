using BookKeeper.Api.Contracts.Common;
using BookKeeper.Api.Contracts.Incomes;
using BookKeeper.Api.Database;
using BookKeeper.Api.Endpoints;
using BookKeeper.Api.Entities;
using BookKeeper.Api.Extensions;
using BookKeeper.Api.Services;
using BookKeeper.Api.Shared;
using MediatR;
using Microsoft.EntityFrameworkCore;

namespace BookKeeper.Api.Features.Incomes;

public static class GetIncomes
{
    public class Query : IRequest<Result<PaginationResult<IncomeResponse>>>
    {
        public int Page { get; set; } = 1;
        public int PageSize { get; set; } = 10;
    }

    internal sealed class Handler(ApplicationDbContext dbContext, UserContext userContext)
        : IRequestHandler<Query, Result<PaginationResult<IncomeResponse>>>
    {
        public async Task<Result<PaginationResult<IncomeResponse>>> Handle(
            Query request,
            CancellationToken cancellationToken)
        {
            string? userId = await userContext.GetUserIdAsync(cancellationToken);
            if (string.IsNullOrWhiteSpace(userId))
            {
                return Result.Failure<PaginationResult<IncomeResponse>>(
                    new Error(
                        "GetIncomes.Unauthorized",
                        "User is not authenticated.",
                        ErrorType.Problem));
            }

            if (!PageRequest.TryGetOffset(request.Page, request.PageSize, out int offset))
            {
                return Result.Failure<PaginationResult<IncomeResponse>>(PageRequest.Invalid);
            }

            IQueryable<Income> owned = dbContext.Incomes.AsNoTracking()
                .Where(i => i.UserId == userId);
            int totalCount = await owned.CountAsync(cancellationToken);

            List<IncomeResponse> incomeQuery = await owned
                .OrderByDescending(i => i.CreatedOnUtc)
                .ThenByDescending(i => i.Id)
                .Skip(offset)
                .Take(request.PageSize)
                .Select(i => new IncomeResponse
                {
                    Id = i.Id,
                    IncomeName = i.IncomeName,
                    Amount = i.Amount,
                    IncomeDateOnLocal = i.IncomeDateOnUtc.ToLocalDate(),
                    Label = new IncomeResponse.IncomeLabelResponse
                    {
                        Id = i.LabelId,
                        Name = i.Label.Name
                    }
                })
                .ToListAsync(cancellationToken);

            return new PaginationResult<IncomeResponse>
            {
                Items = incomeQuery,
                Page = request.Page,
                PageSize = request.PageSize,
                TotalCount = totalCount
            };
        }
    }
}

public class GetIncomesEndpoint : IEndpoint
{
    public void MapEndpoints(IEndpointRouteBuilder app)
    {
        app.MapGet("api/incomes", async (int? page, int? pageSize, ISender sender) =>
        {
            Result<PaginationResult<IncomeResponse>> result = await sender.Send(
                new GetIncomes.Query
                {
                    Page = page ?? 1,
                    PageSize = pageSize ?? 10
                });

            return result.Match(Results.Ok, ApiResults.Problem);
        })
        .RequireAuthorization()
        .WithTags(Tags.Incomes);
    }
}
