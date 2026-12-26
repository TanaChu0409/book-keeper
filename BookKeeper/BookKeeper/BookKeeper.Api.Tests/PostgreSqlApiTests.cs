using System.Globalization;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Reflection;
using System.Text.Json;
using BookKeeper.Api.Clock;
using BookKeeper.Api.Contracts.Auth;
using BookKeeper.Api.Database;
using BookKeeper.Api.Entities;
using BookKeeper.Api.Features.Statistics;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Quartz;
using Xunit;

namespace BookKeeper.Api.Tests;

[Trait("Category", "PostgreSql")]
public class PostgreSqlApiTests : IClassFixture<BookKeeperTestHost>
{
    private const string WebSessionPath = "/api/web/session";
    private const string CsrfHeader = "X-BookKeeper-CSRF";
    private static readonly System.Text.Json.JsonSerializerOptions WebJson = new(JsonSerializerDefaults.Web);
    private readonly BookKeeperTestHost _host;

    public PostgreSqlApiTests(BookKeeperTestHost host) => _host = host;

    [Fact]
    public async Task BrowserSessionsProtectWritesReopenUntilExpiryAndRevokeOnLogout()
    {
        var clock = new BrowserClock();
        using HttpClient browser = _host.CreateBrowserClient(clock);
        string email = $"{Guid.NewGuid():N}@example.test";
        var registration = new RegisterUserRequest
        {
            Email = email,
            Name = "Browser session tests",
            Password = BookKeeperTestHost.Password,
            ConfirmPassword = BookKeeperTestHost.Password,
        };
        var login = new LoginUserRequest { Email = email, Password = BookKeeperTestHost.Password };

        using HttpResponseMessage rejectedRegistration = await browser.PostAsJsonAsync($"{WebSessionPath}/register", registration);
        Assert.Equal(HttpStatusCode.BadRequest, rejectedRegistration.StatusCode);
        using HttpResponseMessage register = await SendBrowserPost(browser, $"{WebSessionPath}/register", registration);
        Assert.Equal(HttpStatusCode.OK, register.StatusCode);
        Assert.Empty(await register.Content.ReadAsStringAsync());
        string setCookie = Assert.Single(register.Headers.GetValues("Set-Cookie"), value =>
            value.StartsWith("__Host-BookKeeperSession=", StringComparison.Ordinal));
        Assert.Contains("secure", setCookie, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("httponly", setCookie, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("samesite=strict", setCookie, StringComparison.OrdinalIgnoreCase);
        Assert.True(register.Headers.CacheControl?.NoStore);
        string session = setCookie.Split(';')[0];

        using HttpResponseMessage profile = await browser.GetAsync("/api/users/me");
        Assert.Equal(HttpStatusCode.OK, profile.StatusCode);
        Assert.Contains(email, await profile.Content.ReadAsStringAsync(), StringComparison.Ordinal);
        Assert.True(profile.Headers.CacheControl?.NoStore);

        var label = new { name = "Browser groceries", isIncome = false };
        using HttpResponseMessage rejectedLabel = await browser.PostAsJsonAsync("/api/labels", label);
        Assert.Equal(HttpStatusCode.BadRequest, rejectedLabel.StatusCode);
        using HttpResponseMessage createdLabel = await SendBrowserPost(browser, "/api/labels", label);
        Assert.Equal(HttpStatusCode.OK, createdLabel.StatusCode);

        using HttpResponseMessage badCredentials = await SendBrowserPost(browser, $"{WebSessionPath}/login", login with { Password = "wrong" });
        Assert.Equal(HttpStatusCode.Unauthorized, badCredentials.StatusCode);
        using HttpResponseMessage firstLogout = await SendBrowserPost(browser, $"{WebSessionPath}/logout", new { });
        Assert.Equal(HttpStatusCode.NoContent, firstLogout.StatusCode);
        await AssertBrowserProfile(browser, session, HttpStatusCode.Unauthorized);

        using HttpResponseMessage signIn = await SendBrowserPost(browser, $"{WebSessionPath}/login", login);
        Assert.Equal(HttpStatusCode.OK, signIn.StatusCode);
        string renewedSession = Assert.Single(signIn.Headers.GetValues("Set-Cookie"), value =>
            value.StartsWith("__Host-BookKeeperSession=", StringComparison.Ordinal)).Split(';')[0];
        clock.Advance(TimeSpan.FromHours(8) - TimeSpan.FromSeconds(1));
        await AssertBrowserProfile(browser, renewedSession, HttpStatusCode.OK);
        clock.Advance(TimeSpan.FromSeconds(1));
        await AssertBrowserProfile(browser, renewedSession, HttpStatusCode.Unauthorized);
    }

    private static async Task<HttpResponseMessage> SendBrowserPost<T>(HttpClient browser, string path, T body)
    {
        using HttpResponseMessage tokens = await browser.GetAsync($"{WebSessionPath}/csrf");
        tokens.EnsureSuccessStatusCode();
        using JsonDocument document = await tokens.Content.ReadFromJsonAsync<JsonDocument>()
            ?? throw new InvalidOperationException("CSRF response was empty.");
        using var request = new HttpRequestMessage(HttpMethod.Post, path) { Content = JsonContent.Create(body) };
        request.Headers.Add(CsrfHeader, document.RootElement.GetProperty("requestToken").GetString());
        return await browser.SendAsync(request);
    }

    private static async Task AssertBrowserProfile(HttpClient browser, string session, HttpStatusCode expected)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, "/api/users/me");
        request.Headers.Add("Cookie", session);
        using HttpResponseMessage response = await browser.SendAsync(request);
        Assert.Equal(expected, response.StatusCode);
    }

    private sealed class BrowserClock : TimeProvider
    {
        private DateTimeOffset _now = DateTimeOffset.FromUnixTimeSeconds(DateTimeOffset.UtcNow.ToUnixTimeSeconds());
        public override DateTimeOffset GetUtcNow() => _now;
        public void Advance(TimeSpan elapsed) => _now += elapsed;
    }

    [Fact]
    public async Task AccountCanRegisterSignInRefreshAndReadItsProfile()
    {
        using HttpClient client = _host.CreateClient();
        string email = $"{Guid.NewGuid():N}@example.test";
        var registration = new RegisterUserRequest { Email = email, Name = "BookKeeper tests", Password = BookKeeperTestHost.Password, ConfirmPassword = BookKeeperTestHost.Password };
        await AssertStatus(client, HttpMethod.Post, "/api/auth/register", HttpStatusCode.BadRequest, registration with { ConfirmPassword = "mismatch" });
        await AssertStatus(client, HttpMethod.Post, "/api/auth/register", HttpStatusCode.BadRequest, registration with { Password = "weak", ConfirmPassword = "weak" });
        AccessTokenDto registered = await Send<AccessTokenDto>(client, HttpMethod.Post, "/api/auth/register", registration);
        await AssertStatus(client, HttpMethod.Post, "/api/auth/register", HttpStatusCode.Conflict, registration);
        await AssertStatus(client, HttpMethod.Post, "/api/auth/login", HttpStatusCode.BadRequest, new LoginUserRequest { Email = "not-email", Password = "" });
        await AssertStatus(client, HttpMethod.Post, "/api/auth/login", HttpStatusCode.Unauthorized, new LoginUserRequest { Email = email, Password = "wrong" });
        await AssertStatus(client, HttpMethod.Post, "/api/auth/login", HttpStatusCode.Unauthorized, new LoginUserRequest { Email = $"{Guid.NewGuid():N}@example.test", Password = BookKeeperTestHost.Password });

        AccessTokenDto loggedIn = await Send<AccessTokenDto>(client, HttpMethod.Post, "/api/auth/login", new LoginUserRequest { Email = email, Password = BookKeeperTestHost.Password });
        Assert.NotEqual(registered.RefreshToken, loggedIn.RefreshToken);
        await AssertStatus(client, HttpMethod.Post, "/api/auth/refresh", HttpStatusCode.BadRequest, new RefreshTokenRequest { RefreshToken = "" });
        await AssertStatus(client, HttpMethod.Post, "/api/auth/refresh", HttpStatusCode.Unauthorized, new RefreshTokenRequest { RefreshToken = registered.RefreshToken });
        AccessTokenDto refreshed = await Send<AccessTokenDto>(client, HttpMethod.Post, "/api/auth/refresh", new RefreshTokenRequest { RefreshToken = loggedIn.RefreshToken });
        Assert.NotEqual(loggedIn.RefreshToken, refreshed.RefreshToken);
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", refreshed.AccessToken);

        JsonElement profile = await Send<JsonElement>(client, HttpMethod.Get, "/api/users/me");
        Assert.Equal(email, profile.GetProperty("email").GetString());
        string id = profile.GetProperty("id").GetString()!;
        await AssertStatus(client, HttpMethod.Get, $"/api/users/{id}", HttpStatusCode.Forbidden);
        await using (AsyncServiceScope scope = _host.Services.CreateAsyncScope())
        {
            UserManager<IdentityUser> users = scope.ServiceProvider.GetRequiredService<UserManager<IdentityUser>>();
            IdentityUser? user = await users.FindByEmailAsync(email);
            Assert.NotNull(user);
            Assert.True((await users.AddToRoleAsync(user, Roles.Admin)).Succeeded);
        }

        AccessTokenDto admin = await Send<AccessTokenDto>(client, HttpMethod.Post, "/api/auth/login", new LoginUserRequest { Email = email, Password = BookKeeperTestHost.Password });
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", admin.AccessToken);
        JsonElement byId = await Send<JsonElement>(client, HttpMethod.Get, $"/api/users/{id}");
        Assert.Equal(id, byId.GetProperty("id").GetString());
        await AssertStatus(client, HttpMethod.Get, "/api/users/not-found", HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task OwnerCanCreateUpdateListAndDeleteLabelsAndTransactions()
    {
        using HttpClient owner = _host.CreateClient();
        await Register(owner);
        string incomeLabel = await CreateLabel(owner, "Salary", true);
        string expenseLabel = await CreateLabel(owner, "Transportation", false);
        string spareLabel = await CreateLabel(owner, "Spare", false);

        await AssertStatus(owner, HttpMethod.Post, "/api/labels", HttpStatusCode.BadRequest, new { name = "", isIncome = false });
        await AssertStatus(owner, HttpMethod.Put, $"/api/labels/{expenseLabel}", HttpStatusCode.BadRequest, new { name = "", isIncome = false });
        await AssertStatus(owner, HttpMethod.Put, "/api/labels/not-found", HttpStatusCode.NotFound, new { name = "Other", isIncome = false });
        await AssertStatus(owner, HttpMethod.Put, $"/api/labels/{expenseLabel}", HttpStatusCode.NoContent, new { name = "Travel", isIncome = false });
        JsonElement label = await Send<JsonElement>(owner, HttpMethod.Get, $"/api/labels/{expenseLabel}");
        Assert.Equal("Travel", label.GetProperty("name").GetString());
        JsonElement labels = await Send<JsonElement>(owner, HttpMethod.Get, "/api/labels?page=1&pageSize=1");
        Assert.Single(labels.GetProperty("items").EnumerateArray());
        JsonElement incomeLabels = await Send<JsonElement>(owner, HttpMethod.Get, "/api/labels/incomes");
        Assert.Contains(incomeLabels.GetProperty("items").EnumerateArray(), item => item.GetProperty("id").GetString() == incomeLabel);
        JsonElement expenseLabels = await Send<JsonElement>(owner, HttpMethod.Get, "/api/labels/expenditures");
        Assert.Contains(expenseLabels.GetProperty("items").EnumerateArray(), item => item.GetProperty("id").GetString() == expenseLabel);

        var income = new { incomeName = "Salary", amount = 1000, incomeDateOnUtc = "2026-01-15", labelId = incomeLabel };
        var expense = new { paymentName = "Rail", amount = 160, paymentDateOnUtc = "2026-01-15", labelId = expenseLabel };
        await AssertStatus(owner, HttpMethod.Post, "/api/incomes", HttpStatusCode.BadRequest, income with { amount = 0 });
        await AssertStatus(owner, HttpMethod.Post, "/api/incomes", HttpStatusCode.NotFound, income with { labelId = "not-found" });
        await AssertStatus(owner, HttpMethod.Post, "/api/expenditures", HttpStatusCode.BadRequest, expense with { amount = 0 });
        await AssertStatus(owner, HttpMethod.Post, "/api/expenditures", HttpStatusCode.NotFound, expense with { labelId = "not-found" });
        string incomeId = await Send<string>(owner, HttpMethod.Post, "/api/incomes", income);
        string expenseId = await Send<string>(owner, HttpMethod.Post, "/api/expenditures", expense);

        using HttpClient other = _host.CreateClient();
        await Register(other);
        await AssertStatus(other, HttpMethod.Get, $"/api/incomes/{incomeId}", HttpStatusCode.NotFound);
        await AssertStatus(other, HttpMethod.Get, $"/api/expenditures/{expenseId}", HttpStatusCode.NotFound);
        await AssertStatus(other, HttpMethod.Get, $"/api/labels/{expenseLabel}", HttpStatusCode.NotFound);
        await AssertStatus(other, HttpMethod.Put, $"/api/incomes/{incomeId}", HttpStatusCode.NotFound, income);
        await AssertStatus(other, HttpMethod.Put, $"/api/expenditures/{expenseId}", HttpStatusCode.NotFound, expense);
        await AssertStatus(other, HttpMethod.Delete, $"/api/incomes/{incomeId}", HttpStatusCode.NotFound);
        await AssertStatus(other, HttpMethod.Delete, $"/api/expenditures/{expenseId}", HttpStatusCode.NotFound);
        Assert.Equal(0, (await Send<JsonElement>(other, HttpMethod.Get, "/api/incomes")).GetProperty("totalCount").GetInt32());
        Assert.Equal(0, (await Send<JsonElement>(other, HttpMethod.Get, "/api/expenditures")).GetProperty("totalCount").GetInt32());

        await AssertStatus(owner, HttpMethod.Put, $"/api/incomes/{incomeId}", HttpStatusCode.BadRequest, income with { amount = -1 });
        await AssertStatus(owner, HttpMethod.Put, $"/api/incomes/{incomeId}", HttpStatusCode.NotFound, income with { labelId = "not-found" });
        await AssertStatus(owner, HttpMethod.Put, $"/api/incomes/{incomeId}", HttpStatusCode.NoContent, income with { amount = 1050 });
        await AssertStatus(owner, HttpMethod.Put, $"/api/expenditures/{expenseId}", HttpStatusCode.BadRequest, expense with { amount = -1 });
        await AssertStatus(owner, HttpMethod.Put, $"/api/expenditures/{expenseId}", HttpStatusCode.NotFound, expense with { labelId = "not-found" });
        await AssertStatus(owner, HttpMethod.Put, $"/api/expenditures/{expenseId}", HttpStatusCode.NoContent, expense with { amount = 180 });
        Assert.Equal(1050m, (await Send<JsonElement>(owner, HttpMethod.Get, $"/api/incomes/{incomeId}")).GetProperty("amount").GetDecimal());
        Assert.Equal(180m, (await Send<JsonElement>(owner, HttpMethod.Get, $"/api/expenditures/{expenseId}")).GetProperty("amount").GetDecimal());
        Assert.Single((await Send<JsonElement>(owner, HttpMethod.Get, "/api/incomes?page=1&pageSize=1")).GetProperty("items").EnumerateArray());
        Assert.Single((await Send<JsonElement>(owner, HttpMethod.Get, "/api/expenditures?page=1&pageSize=1")).GetProperty("items").EnumerateArray());
        await AssertStatus(owner, HttpMethod.Delete, $"/api/incomes/{incomeId}", HttpStatusCode.NoContent);
        await AssertStatus(owner, HttpMethod.Delete, $"/api/expenditures/{expenseId}", HttpStatusCode.NoContent);
        await AssertStatus(owner, HttpMethod.Delete, $"/api/labels/{spareLabel}", HttpStatusCode.NoContent);
        await AssertStatus(owner, HttpMethod.Delete, "/api/labels/not-found", HttpStatusCode.NotFound);
        await using AsyncServiceScope scope = _host.Services.CreateAsyncScope();
        ApplicationDbContext db = scope.ServiceProvider.GetRequiredService<ApplicationDbContext>();
        Assert.True(await db.Labels.AnyAsync(labelRecord => labelRecord.Id == spareLabel && labelRecord.IsDeleted));
        Assert.Equal(0, (await Send<JsonElement>(owner, HttpMethod.Get, "/api/incomes")).GetProperty("totalCount").GetInt32());
        Assert.Equal(0, (await Send<JsonElement>(owner, HttpMethod.Get, "/api/expenditures")).GetProperty("totalCount").GetInt32());
    }

    [Fact]
    public async Task LookupPagesCountOwnedRowsAndExcludeDeletedLabelsWhileHistoryKeepsTheName()
    {
        using HttpClient owner = _host.CreateClient();
        await Register(owner);
        string archived = await CreateLabel(owner, "Archived category", true);
        string active = await CreateLabel(owner, "Current category", true);
        var income = new { incomeName = "Income", incomeDateOnUtc = "2026-01-15", labelId = archived, amount = 9007199254740993m };
        string first = await Send<string>(owner, HttpMethod.Post, "/api/incomes", income);
        string second = await Send<string>(owner, HttpMethod.Post, "/api/incomes", income with { labelId = active });

        JsonElement pageOne = await Send<JsonElement>(owner, HttpMethod.Get, "/api/incomes?pageSize=1");
        Assert.Equal(2, pageOne.GetProperty("totalCount").GetInt32());
        Assert.True(pageOne.GetProperty("hasNextPage").GetBoolean());
        Assert.Equal(second, pageOne.GetProperty("items")[0].GetProperty("id").GetString());
        JsonElement pageTwo = await Send<JsonElement>(owner, HttpMethod.Get, "/api/incomes?page=2&pageSize=1");
        Assert.Equal(first, pageTwo.GetProperty("items")[0].GetProperty("id").GetString());
        Assert.Equal(income.amount, pageTwo.GetProperty("items")[0].GetProperty("amount").GetDecimal());
        await AssertStatus(owner, HttpMethod.Get, "/api/incomes?page=2147483647&pageSize=100", HttpStatusCode.BadRequest);
        await AssertStatus(owner, HttpMethod.Post, "/api/incomes", HttpStatusCode.BadRequest, income with { amount = 1.25m });

        await AssertStatus(owner, HttpMethod.Delete, $"/api/labels/{archived}", HttpStatusCode.NoContent);
        await AssertStatus(owner, HttpMethod.Post, "/api/incomes", HttpStatusCode.NotFound, income);
        JsonElement labelPage = await Send<JsonElement>(owner, HttpMethod.Get, "/api/labels/incomes?pageSize=1");
        Assert.Equal(1, labelPage.GetProperty("totalCount").GetInt32());
        Assert.Equal(active, labelPage.GetProperty("items")[0].GetProperty("id").GetString());
        JsonElement history = await Send<JsonElement>(owner, HttpMethod.Get, $"/api/incomes/{first}");
        Assert.Equal("Archived category", history.GetProperty("label").GetProperty("name").GetString());
    }

    [Fact]
    public async Task LiveMonthlySummaryAggregatesAllOwnedRowsAndReturnsBoundedStableRecentTransactions()
    {
        using HttpClient owner = _host.CreateClient();
        await Register(owner);
        string incomeLabel = await CreateLabel(owner, "Salary", true);
        string rentLabel = await CreateLabel(owner, "Rent", false);
        string foodLabel = await CreateLabel(owner, "Food", false);
        const decimal largeAmount = 9007199254740993m;

        for (int day = 1; day <= 10; day++)
        {
            await Send<string>(owner, HttpMethod.Post, "/api/incomes", new
            {
                incomeName = $"Income {day}", amount = largeAmount, incomeDateOnUtc = $"2026-12-{day:00}", labelId = incomeLabel
            });
            await Send<string>(owner, HttpMethod.Post, "/api/expenditures", new
            {
                paymentName = $"Expense {day}", amount = day, paymentDateOnUtc = $"2026-12-{day:00}", labelId = day % 2 == 0 ? rentLabel : foodLabel
            });
        }

        await Send<string>(owner, HttpMethod.Post, "/api/incomes", new
        {
            incomeName = "Outside month", amount = largeAmount, incomeDateOnUtc = "2027-01-01", labelId = incomeLabel
        });
        await Send<string>(owner, HttpMethod.Post, "/api/expenditures", new
        {
            paymentName = "Outside month", amount = 100, paymentDateOnUtc = "2026-11-30", labelId = rentLabel
        });
        await AssertStatus(owner, HttpMethod.Delete, $"/api/labels/{foodLabel}", HttpStatusCode.NoContent);

        using HttpClient other = _host.CreateClient();
        await Register(other);
        string otherIncomeLabel = await CreateLabel(other, "Other salary", true);
        await Send<string>(other, HttpMethod.Post, "/api/incomes", new
        {
            incomeName = "Other account", amount = 700, incomeDateOnUtc = "2026-12-15", labelId = otherIncomeLabel
        });

        JsonElement summary = await Send<JsonElement>(owner, HttpMethod.Get, "/api/statistics/live-monthly?year=2026&month=12");
        Assert.Equal(2026, summary.GetProperty("year").GetInt32());
        Assert.Equal(12, summary.GetProperty("month").GetInt32());
        Assert.Equal(largeAmount * 10, summary.GetProperty("totalIncomeAmount").GetDecimal());
        Assert.Equal(55m, summary.GetProperty("totalExpendAmount").GetDecimal());
        Assert.Equal(largeAmount * 10 - 55m, summary.GetProperty("sumAmount").GetDecimal());

        JsonElement categories = summary.GetProperty("expendituresByCategory");
        Assert.Equal(2, categories.GetArrayLength());
        Assert.Equal(30m, categories[0].GetProperty("amount").GetDecimal());
        Assert.Equal("Rent", categories[0].GetProperty("labelName").GetString());
        Assert.Equal(25m, categories[1].GetProperty("amount").GetDecimal());
        Assert.Equal("Food", categories[1].GetProperty("labelName").GetString());

        JsonElement recent = summary.GetProperty("recentTransactions");
        Assert.Equal(8, recent.GetArrayLength());
        Assert.Equal("2026-12-10", recent[0].GetProperty("date").GetString());
        Assert.Equal("Income 10", recent[0].GetProperty("name").GetString());
        Assert.Equal("2026-12-10", recent[1].GetProperty("date").GetString());
        Assert.Equal("Expense 10", recent[1].GetProperty("name").GetString());

        JsonElement otherSummary = await Send<JsonElement>(other, HttpMethod.Get, "/api/statistics/live-monthly?year=2026&month=12");
        Assert.Equal(700m, otherSummary.GetProperty("totalIncomeAmount").GetDecimal());
        Assert.Equal(0m, otherSummary.GetProperty("totalExpendAmount").GetDecimal());
        Assert.Empty(otherSummary.GetProperty("expendituresByCategory").EnumerateArray());

        await AssertStatus(owner, HttpMethod.Get, "/api/statistics/live-monthly?year=2101&month=1", HttpStatusCode.BadRequest);
        await AssertStatus(owner, HttpMethod.Get, "/api/statistics/live-monthly?year=2026&month=13", HttpStatusCode.BadRequest);
        using HttpClient anonymous = _host.CreateClient();
        await AssertStatus(anonymous, HttpMethod.Get, "/api/statistics/live-monthly?year=2026&month=12", HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task LiveMonthlySummaryReturnsZeroForMonthWithoutTransactions()
    {
        using HttpClient client = _host.CreateClient();
        await Register(client);

        JsonElement summary = await Send<JsonElement>(client, HttpMethod.Get, "/api/statistics/live-monthly?year=2026&month=12");

        Assert.Equal(0m, summary.GetProperty("totalIncomeAmount").GetDecimal());
        Assert.Equal(0m, summary.GetProperty("totalExpendAmount").GetDecimal());
        Assert.Equal(0m, summary.GetProperty("sumAmount").GetDecimal());
        Assert.Empty(summary.GetProperty("expendituresByCategory").EnumerateArray());
        Assert.Empty(summary.GetProperty("recentTransactions").EnumerateArray());
    }

    [Fact]
    public async Task ReportingJobsUseTaipeiPeriodsAndUpdateExistingRows()
    {
        using HttpClient client = _host.CreateClient();
        await Register(client);
        string incomeLabel = await CreateLabel(client, "Salary", true);
        string expenseLabel = await CreateLabel(client, "Transport", false);

        // At 16:00 UTC it is already midnight in Taiwan. The previous week,
        // month, and year share Dec 30, while the daily job uses Jan 5.
        var income = new { incomeName = "Salary", amount = 1000, incomeDateOnUtc = "2026-12-30", labelId = incomeLabel };
        var expense = new { paymentName = "Train", amount = 300, paymentDateOnUtc = "2026-12-30", labelId = expenseLabel };
        await Send<string>(client, HttpMethod.Post, "/api/incomes", income);
        await Send<string>(client, HttpMethod.Post, "/api/expenditures", expense);
        await Send<string>(client, HttpMethod.Post, "/api/incomes", income with { amount = 500, incomeDateOnUtc = "2027-01-05" });
        await Send<string>(client, HttpMethod.Post, "/api/expenditures", expense with { amount = 100, paymentDateOnUtc = "2027-01-05" });

        var clock = new DateTimeProvider(new FixedTimeProvider(new DateTimeOffset(2027, 1, 4, 16, 0, 0, TimeSpan.Zero)));
        await RunStatistics(clock);
        await AssertReportedNet(client, "/api/statistics/daily?date=2027-01-05", 400m);
        await AssertReportedNet(client, "/api/statistics/weekly?year=2026&month=12", 700m);
        await AssertReportedNet(client, "/api/statistics/monthly?year=2026&month=12", 700m);
        await AssertReportedNet(client, "/api/statistics/yearly?year=2026", 700m);

        await Send<string>(client, HttpMethod.Post, "/api/expenditures", expense with { amount = 50 });
        await RunStatistics(clock);
        await AssertReportedNet(client, "/api/statistics/daily?startDate=2027-01-05&endDate=2027-01-05", 400m);
        await AssertReportedNet(client, "/api/statistics/weekly?year=2026&month=12&weekOfMonth=4", 650m);
        await AssertReportedNet(client, "/api/statistics/monthly?year=2026", 650m);
        await AssertReportedNet(client, "/api/statistics/yearly", 650m);
        await AssertStatus(client, HttpMethod.Get, "/api/statistics/daily?startDate=2027-01-05", HttpStatusCode.BadRequest);
        await AssertStatus(client, HttpMethod.Get, "/api/statistics/weekly?year=2026&month=13", HttpStatusCode.BadRequest);
        await AssertStatus(client, HttpMethod.Get, "/api/statistics/monthly?year=2026&month=13", HttpStatusCode.BadRequest);
        await AssertStatus(client, HttpMethod.Get, "/api/statistics/yearly?year=1899", HttpStatusCode.BadRequest);
    }

    [Fact]
    public void ApplicationAndIdentityMigrationsCanGenerateForwardAndRollbackSql()
    {
        using IServiceScope scope = _host.Services.CreateScope();
        ApplicationDbContext application = scope.ServiceProvider.GetRequiredService<ApplicationDbContext>();
        ApplicationIdentityDbContext identity = scope.ServiceProvider.GetRequiredService<ApplicationIdentityDbContext>();
        AssertMigrationScripts(application, "expenditures");
        AssertMigrationScripts(identity, "asp_net_users");
    }

    private static void AssertMigrationScripts(DbContext db, string table)
    {
        IMigrator migrator = db.GetService<IMigrator>();
        string forward = migrator.GenerateScript(options: MigrationsSqlGenerationOptions.Idempotent);
        string rollback = migrator.GenerateScript(db.Database.GetMigrations().Last(), Migration.InitialDatabase);
        Assert.Contains(table, forward, StringComparison.Ordinal);
        Assert.Contains(table, rollback, StringComparison.Ordinal);
        Assert.Contains("DROP TABLE", rollback, StringComparison.Ordinal);
        Assert.NotNull(db.GetService<IMigrationsAssembly>().ModelSnapshot?.Model);
    }

    private async Task RunStatistics(IDateTimeProvider clock)
    {
        await using AsyncServiceScope scope = _host.Services.CreateAsyncScope();
        IJobExecutionContext context = DispatchProxy.Create<IJobExecutionContext, JobContextProxy>();
        IJob[] jobs =
        [
            ActivatorUtilities.CreateInstance<CreateStatisticOfDate.ProcessStatisticOfDate>(scope.ServiceProvider, clock),
            ActivatorUtilities.CreateInstance<CreateStatisticOfWeek.ProcessStatisticOfWeek>(scope.ServiceProvider, clock),
            ActivatorUtilities.CreateInstance<CreateStatisticOfMonth.ProcessStatisticOfMonth>(scope.ServiceProvider, clock),
            ActivatorUtilities.CreateInstance<CreateStatisticOfYear.ProcessStatisticOfYear>(scope.ServiceProvider, clock)
        ];

        foreach (IJob job in jobs)
        {
            await job.Execute(context);
        }
    }

    private static async Task AssertReportedNet(HttpClient client, string path, decimal expected)
    {
        JsonElement page = await Send<JsonElement>(client, HttpMethod.Get, path);
        JsonElement row = Assert.Single(page.GetProperty("items").EnumerateArray());
        Assert.Equal(expected, row.GetProperty("sumAmount").GetDecimal());
    }

    private static async Task Register(HttpClient client)
    {
        AccessTokenDto tokens = await Send<AccessTokenDto>(client, HttpMethod.Post, "/api/auth/register", new RegisterUserRequest
        {
            Email = $"{Guid.NewGuid():N}@example.test", Name = "Test account",
            Password = BookKeeperTestHost.Password, ConfirmPassword = BookKeeperTestHost.Password
        });
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", tokens.AccessToken);
    }

    private static Task<string> CreateLabel(HttpClient client, string name, bool isIncome) =>
        Send<string>(client, HttpMethod.Post, "/api/labels", new { name, isIncome });

    private static async Task<T> Send<T>(HttpClient client, HttpMethod method, string path, object? body = null)
    {
        using var request = new HttpRequestMessage(method, path);
        if (body is not null)
        {
            request.Content = JsonContent.Create(body);
        }

        using HttpResponseMessage response = await client.SendAsync(request);
        string content = await response.Content.ReadAsStringAsync();
        Assert.True(response.StatusCode == HttpStatusCode.OK, $"{method} {path}: {(int)response.StatusCode} {content}");
        return JsonSerializer.Deserialize<T>(content, WebJson)!;
    }

    private static async Task AssertStatus(HttpClient client, HttpMethod method, string path, HttpStatusCode status, object? body = null)
    {
        using var request = new HttpRequestMessage(method, path);
        if (body is not null)
        {
            request.Content = JsonContent.Create(body);
        }

        using HttpResponseMessage response = await client.SendAsync(request);
        Assert.Equal(status, response.StatusCode);
    }

    private sealed class FixedTimeProvider(DateTimeOffset instant) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => instant;
    }

    public class JobContextProxy : DispatchProxy
    {
        protected override object Invoke(MethodInfo? targetMethod, object?[]? args) =>
            targetMethod?.Name == "get_CancellationToken" ? CancellationToken.None : throw new NotSupportedException(targetMethod?.Name);
    }
}

public sealed class BookKeeperTestHost : IDisposable
{
    internal const string Password = "TestAccount123!";
    private readonly Factory _factory = new();

    internal IServiceProvider Services => _factory.Services;
    internal HttpClient CreateClient() => _factory.CreateClient(new WebApplicationFactoryClientOptions { AllowAutoRedirect = false });
    internal HttpClient CreateBrowserClient(TimeProvider clock) =>
        _factory.WithWebHostBuilder(builder => builder.ConfigureServices(services =>
        {
            services.RemoveAll<TimeProvider>();
            services.AddSingleton(clock);
        })).CreateClient(new WebApplicationFactoryClientOptions
        {
            BaseAddress = new Uri("https://localhost"),
            AllowAutoRedirect = false,
        });

    public void Dispose() => _factory.Dispose();

    private sealed class Factory : WebApplicationFactory<Program>
    {
        protected override void ConfigureWebHost(IWebHostBuilder builder)
        {
            if (!int.TryParse(Environment.GetEnvironmentVariable("BOOKKEEPER_SMOKE_DB_PORT"), CultureInfo.InvariantCulture, out int port) ||
                port is < 1 or > 65535)
            {
                throw new InvalidOperationException("Integration tests require BOOKKEEPER_SMOKE_DB_PORT for disposable localhost PostgreSQL.");
            }

            builder.UseEnvironment("Development");
            builder.ConfigureAppConfiguration((_, configuration) =>
                configuration.AddInMemoryCollection(new Dictionary<string, string?>
                {
                    ["ConnectionStrings:Database"] = $"Host=127.0.0.1;Port={port};Database=bookkeeper_smoke;Username=bookkeeper_smoke;Password=ci-smoke-only"
                }));
        }
    }
}
