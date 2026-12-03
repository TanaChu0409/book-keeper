using BookKeeper.Api.Clock;
using BookKeeper.Api.Entities;
using BookKeeper.Api.Features.Statistics;
using FluentValidation.Results;
using Xunit;

namespace BookKeeper.Api.Tests;

public class StatisticsTests
{
    private static readonly DateOnly SampleDate = new(2026, 1, 15);

    [Theory]
    [InlineData(2026, 12, 31, 15, 59, 2026, 12, 31, 2026, 11)]
    [InlineData(2026, 12, 31, 16, 0, 2027, 1, 1, 2026, 12)]
    [InlineData(2024, 2, 29, 15, 59, 2024, 2, 29, 2024, 1)]
    [InlineData(2024, 2, 29, 16, 0, 2024, 3, 1, 2024, 2)]
    public void UtcInstantsUseTaipeiDateAndPreviousReportingMonth(
        int year, int month, int day, int hour, int minute,
        int expectedLocalYear, int expectedLocalMonth, int expectedLocalDay,
        int expectedReportYear, int expectedReportMonth)
    {
        var instant = new DateTimeOffset(year, month, day, hour, minute, 0, TimeSpan.Zero);
        var clock = new DateTimeProvider(new FixedTimeProvider(instant));

        Assert.Equal(instant.UtcDateTime, clock.UtcNow);
        Assert.Equal(new DateOnly(expectedLocalYear, expectedLocalMonth, expectedLocalDay), clock.TaipeiToday);
        Assert.Equal(new DateOnly(expectedReportYear, expectedReportMonth, 1), CreateStatisticOfMonth.GetTargetMonth(clock));
    }

    [Theory]
    [InlineData(0, 0, 0)]
    [InlineData(80, 120, 40)]
    [InlineData(120, 80, -40)]
    [InlineData(75, 75, 0)]
    public void AllStatisticPeriodsRecomputeNetIncome(int expenditure, int income, int expected)
    {
        StatisticOfDate day = StatisticOfDate.Create(SampleDate, expenditure, income, "user-id");
        StatisticOfWeek week = StatisticOfWeek.Create(2026, 1, 2, expenditure, income, "user-id");
        StatisticOfMonth month = StatisticOfMonth.Create(2026, 1, expenditure, income, "user-id");
        StatisticOfYear year = StatisticOfYear.Create(2026, expenditure, income, "user-id");

        Assert.Equal((decimal)expected, day.SumAmount);
        Assert.Equal((decimal)expected, week.SumAmount);
        Assert.Equal((decimal)expected, month.SumAmount);
        Assert.Equal((decimal)expected, year.SumAmount);

        day.UpdateAmounts(65m, 50m);
        week.UpdateAmounts(65m, 50m);
        month.UpdateAmounts(65m, 50m);
        year.UpdateAmounts(65m, 50m);

        Assert.Equal((65m, 50m, -15m), (day.TotalExpendAmount, day.TotalIncomeAmount, day.SumAmount));
        Assert.Equal((65m, 50m, -15m), (week.TotalExpendAmount, week.TotalIncomeAmount, week.SumAmount));
        Assert.Equal((65m, 50m, -15m), (month.TotalExpendAmount, month.TotalIncomeAmount, month.SumAmount));
        Assert.Equal((65m, 50m, -15m), (year.TotalExpendAmount, year.TotalIncomeAmount, year.SumAmount));
    }

    [Fact]
    public void DailyStatisticsRejectInvalidDateRanges()
    {
        var validator = new GetDailyStatistics.Validator();
        Assert.False(validator.Validate(new GetDailyStatistics.Query { Date = SampleDate, StartDate = SampleDate, EndDate = SampleDate }).IsValid);
        Assert.False(validator.Validate(new GetDailyStatistics.Query { StartDate = SampleDate }).IsValid);
        Assert.False(validator.Validate(new GetDailyStatistics.Query { EndDate = SampleDate }).IsValid);
        Assert.False(validator.Validate(new GetDailyStatistics.Query { StartDate = SampleDate.AddDays(1), EndDate = SampleDate }).IsValid);
        Assert.True(validator.Validate(new GetDailyStatistics.Query { StartDate = SampleDate, EndDate = SampleDate }).IsValid);
    }

    [Theory]
    [InlineData(1900, 1, 1, 100, true)]
    [InlineData(2100, 12, 1, 1, true)]
    [InlineData(1899, 1, 1, 10, false)]
    [InlineData(2101, 1, 1, 10, false)]
    [InlineData(2026, 0, 1, 10, false)]
    [InlineData(2026, 13, 1, 10, false)]
    [InlineData(2026, 1, 0, 10, false)]
    [InlineData(2026, 1, 1, 101, false)]
    public void MonthlyStatisticsValidateYearMonthAndPagination(int year, int month, int page, int pageSize, bool expected)
    {
        ValidationResult result = new GetMonthlyStatistics.Validator().Validate(new GetMonthlyStatistics.Query
        {
            Year = year, Month = month, Page = page, PageSize = pageSize
        });

        Assert.Equal(expected, result.IsValid);
    }

    private sealed class FixedTimeProvider(DateTimeOffset instant) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => instant;
    }
}
