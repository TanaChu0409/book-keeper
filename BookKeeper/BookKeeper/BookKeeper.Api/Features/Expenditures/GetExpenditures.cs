using System.Dynamic;
using BookKeeper.Api.Contracts.Common;
using BookKeeper.Api.Contracts.Expenditures;
using BookKeeper.Api.Database;
using BookKeeper.Api.Endpoints;
using BookKeeper.Api.Entities;
using BookKeeper.Api.Extensions;
using BookKeeper.Api.Services;
using BookKeeper.Api.Shared;
using MediatR;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;

namespace BookKeeper.Api.Features.Expenditures;

public static class GetExpenditures
{
    public class Query : IRequest<Result<PaginationResult<ExpenditureResponse>>>
    {
        public int Page { get; set; } = 1;
        public int PageSize { get; set; } = 10;
    }

    internal sealed class Handler(ApplicationDbContext dbContext, UserContext userContext)
        : IRequestHandler<Query, Result<PaginationResult<ExpenditureResponse>>>
    {
        public async Task<Result<PaginationResult<ExpenditureResponse>>> Handle(
            Query request,
            CancellationToken cancellationToken)
        {
            string? userId = await userContext.GetUserIdAsync(cancellationToken);
            if (string.IsNullOrWhiteSpace(userId))
            {
                return Result.Failure<PaginationResult<ExpenditureResponse>>(
                    new Error(
                        "GetExpenditures.Unauthorized",
                        "User is not authenticated.",
                        ErrorType.Problem));
            }

            if (!PageRequest.TryGetOffset(request.Page, request.PageSize, out int offset))
            {
                return Result.Failure<PaginationResult<ExpenditureResponse>>(PageRequest.Invalid);
            }

            IQueryable<Expenditure> owned = dbContext.Expenditures.AsNoTracking()
                .Where(e => e.UserId == userId);
            int totalCount = await owned.CountAsync(cancellationToken);

            List<ExpenditureResponse> expenditureQuery = await owned
                .OrderByDescending(e => e.CreatedOnUtc)
                .ThenByDescending(e => e.Id)
                .Skip(offset)
                .Take(request.PageSize)
                .Select(e => new ExpenditureResponse
                {
                    Id = e.Id,
                    PaymentName = e.PaymentName,
                    Amount = e.Amount,
                    PaymentDateOnLocal = e.PaymentDateOnUtc.ToLocalDate(),
                    Label = new ExpenditureResponse.ExpenditureLabelResponse
                    {
                        Id = e.LabelId,
                        Name = e.Label.Name
                    }
                })
                .ToListAsync(cancellationToken);

            return new PaginationResult<ExpenditureResponse>
            {
                Items = expenditureQuery,
                Page = request.Page,
                PageSize = request.PageSize,
                TotalCount = totalCount
            };
        }
    }
}

public class GetExpendituresEndpoint : IEndpoint
{
    public void MapEndpoints(IEndpointRouteBuilder app)
    {
        app.MapGet("api/expenditures", async (int? page, int? pageSize, ISender sender) =>
        {
            Result<PaginationResult<ExpenditureResponse>> result = await sender.Send(
                new GetExpenditures.Query
                {
                    Page = page ?? 1,
                    PageSize = pageSize ?? 10
                });
            return result.Match(Results.Ok, ApiResults.Problem);
        })
        .RequireAuthorization()
        .WithTags(Tags.Expenditures);
    }
}
