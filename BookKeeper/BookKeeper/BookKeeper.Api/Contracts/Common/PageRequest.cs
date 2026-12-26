using BookKeeper.Api.Shared;

namespace BookKeeper.Api.Contracts.Common;

internal static class PageRequest
{
    public static Error Invalid { get; } = new("Pagination.Invalid",
        "Page must be positive, page size must be between 1 and 100, and offset must fit in an integer.", ErrorType.Validation);

    public static bool TryGetOffset(int page, int pageSize, out int offset)
    {
        long requestedOffset = (page - 1L) * pageSize;
        if (page < 1 || pageSize is < 1 or > 100 || requestedOffset > int.MaxValue)
        {
            offset = 0;
            return false;
        }

        offset = (int)requestedOffset;
        return true;
    }
}
