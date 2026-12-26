using BookKeeper.Api.Contracts.Common;
using BookKeeper.Api.Contracts.Labels;
using BookKeeper.Api.Database;
using BookKeeper.Api.Endpoints;
using BookKeeper.Api.Entities;
using BookKeeper.Api.Extensions;
using BookKeeper.Api.Services;
using BookKeeper.Api.Shared;
using MediatR;
using Microsoft.EntityFrameworkCore;

namespace BookKeeper.Api.Features.Labels;

public static class GetExpenditureLabels
{
    public class Query : IRequest<Result<PaginationResult<LabelResponse>>>
    {
        public int Page { get; set; } = 1;
        public int PageSize { get; set; } = 10;
    }

    internal sealed class Handler(
        ApplicationDbContext dbContext,
        UserContext userContext)
        : IRequestHandler<Query, Result<PaginationResult<LabelResponse>>>
    {
        public async Task<Result<PaginationResult<LabelResponse>>> Handle(
            Query request,
            CancellationToken cancellationToken)
        {
            string? userId = await userContext.GetUserIdAsync(cancellationToken);
            if (string.IsNullOrWhiteSpace(userId))
            {
                return Result.Failure<PaginationResult<LabelResponse>>(
                    new Error(
                        "GetExpenditureLabels.Unauthorized",
                        "User is not authenticated.",
                        ErrorType.Problem));
            }

            if (!PageRequest.TryGetOffset(request.Page, request.PageSize, out int offset))
            {
                return Result.Failure<PaginationResult<LabelResponse>>(PageRequest.Invalid);
            }

            IQueryable<Label> owned = dbContext.Labels.AsNoTracking()
                .Where(l => !l.IsIncome && l.UserId == userId && !l.IsDeleted);
            int totalCount = await owned.CountAsync(cancellationToken);

            List<LabelResponse> labelQuery = await owned
                .OrderByDescending(l => l.CreatedOnUtc)
                .ThenByDescending(l => l.Id)
                .Skip(offset)
                .Take(request.PageSize)
                .Select(label => new LabelResponse
                 {
                     Id = label.Id,
                     Name = label.Name,
                     IsIncome = label.IsIncome
                 })
                 .ToListAsync(cancellationToken);

            return new PaginationResult<LabelResponse>
            {
                Items = labelQuery,
                Page = request.Page,
                PageSize = request.PageSize,
                TotalCount = totalCount
            };
        }
    }
}

public class GetExpenditureLabelsEndpoint : IEndpoint
{
    public void MapEndpoints(IEndpointRouteBuilder app)
    {
        app.MapGet("api/labels/expenditures", async (int? page, int? pageSize, ISender sender) =>
        {
            Result<PaginationResult<LabelResponse>> result = await sender.Send(
                new GetExpenditureLabels.Query
                {
                    Page = page ?? 1,
                    PageSize = pageSize ?? 10
                });

            return result.Match(Results.Ok, ApiResults.Problem);
        })
        .RequireAuthorization()
        .WithTags(Tags.Labels);
    }
}
