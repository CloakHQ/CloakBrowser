using System.Diagnostics;
using System.Runtime.InteropServices;
using CloakBrowser.Human;
using Microsoft.Playwright;

namespace CloakBrowser;

/// <summary>
/// Core browser launch functions for CloakBrowser - thin wrappers around Playwright
/// that use the patched stealth Chromium binary instead of stock Chromium.
///
/// Direct port of Python <c>cloakbrowser/browser.py</c>. Because .NET Playwright is
/// async-only, only the async launch surface is provided.
/// </summary>
public static class CloakLauncher
{
    // -----------------------------------------------------------------------
    // launch - returns a Browser handle
    // -----------------------------------------------------------------------

    /// <summary>Launch a stealth Chromium browser. Returns a <see cref="CloakBrowserHandle"/>.</summary>
    public static async Task<CloakBrowserHandle> LaunchAsync(LaunchOptions? options = null)
    {
        options ??= new LaunchOptions();

        var launchOptions = await BuildLaunchOptionsAsync(options).ConfigureAwait(false);
        var denialPath = DenialPathFrom(launchOptions);
        CloakLog.Debug($"Launching stealth Chromium (headless={options.Headless}, args={launchOptions.Args!.Count()})");

        var playwright = await Playwright.CreateAsync().ConfigureAwait(false);
        // Only the launch is wrapped for license-error mapping (mirrors Python/JS).
        IBrowser browser;
        try
        {
            browser = await playwright.Chromium.LaunchAsync(launchOptions).ConfigureAwait(false);
        }
        catch (Exception ex)
        {
            playwright.Dispose();
            var lic = License.LicenseErrorFrom(ex, denialPath);
            if (lic is not null) throw lic;
            throw;
        }

        // Post-launch handle construction: a failure here is not a license issue,
        // but the browser + Playwright still need tearing down.
        try
        {
            var humanCfg = options.Humanize
                ? HumanConfigFactory.Resolve(options.HumanPreset, options.HumanConfig)
                : null;
            // New pages/contexts default to NoViewport: headed tracks the real window,
            // headless reports coherent dimensions natively (see ViewportDefaults).
            return new CloakBrowserHandle(
                playwright, browser, options.Humanize, humanCfg, denialPath);
        }
        catch
        {
            try { await browser.CloseAsync().ConfigureAwait(false); }
            catch (Exception closeEx) { CloakLog.Warning($"browser cleanup after post-launch failure failed: {closeEx.Message}"); }
            playwright.Dispose();
            throw;
        }
    }

    /// <summary>
    /// Build the Playwright launch options <see cref="LaunchAsync"/> uses, without starting
    /// Chromium. Use it with your own Playwright instance:
    /// <c>var opts = await CloakLauncher.BuildLaunchOptionsAsync(o);
    /// var browser = CloakLauncher.GuardBrowser(await pw.Chromium.LaunchAsync(opts), opts);</c>.
    /// Wrap the launch call with <see cref="LicenseErrorFrom"/> so a license denial during
    /// launch also surfaces as <see cref="CloakBrowserLicenseError"/>.
    /// Humanize options on <paramref name="options"/> are ignored here; wrap with
    /// <see cref="Wrappers.Humanize.Browser"/> before <see cref="GuardBrowser"/>.
    /// </summary>
    public static async Task<BrowserTypeLaunchOptions> BuildLaunchOptionsAsync(LaunchOptions? options = null)
    {
        options ??= new LaunchOptions();

        string binaryPath = await Download.EnsureBinaryAsync(
            options.LicenseKey, options.BrowserVersion,
            releaseChannel: options.ReleaseChannel).ConfigureAwait(false);
        var (timezone, locale, exitIp) = await MaybeResolveGeoIpAsync(
            options.GeoIp, options.Proxy, options.Timezone, options.Locale, options.Args).ConfigureAwait(false);
        var proxyResolution = ProxyResolver.Resolve(options.Proxy);
        var args = await ResolveWebRtcArgsAsync(options.Args, options.Proxy).ConfigureAwait(false);
        args = MaybeAppendWebRtcExitIp(args, exitIp);

        var combined = new List<string>(args ?? new List<string>());
        combined.AddRange(proxyResolution.ExtraArgs);
        var chromeArgs = BuildArgs(options.StealthArgs, combined, timezone, locale, options.Headless, options.ExtensionPaths,
            startMaximized: true);
        MaybeWarnWindowsFonts(chromeArgs);

        // Per-launch denial file: the binary records a post-handshake license
        // denial here so GuardBrowser / the handle can surface it (see LicenseGuard).
        // Only when a key is in play (none only with a CLOAKBROWSER_BINARY_PATH override).
        var denialPath = License.ResolveLicenseKey(options.LicenseKey) != null
            ? License.MintDenialFile()
            : null;

        return new BrowserTypeLaunchOptions
        {
            ExecutablePath = binaryPath,
            Headless = options.Headless,
            Args = chromeArgs,
            IgnoreDefaultArgs = Config.IgnoreDefaultArgs,
            Proxy = proxyResolution.PlaywrightProxy,
            Env = License.BuildLaunchEnv(options.LicenseKey, statusFile: denialPath),
        };
    }

    /// <summary>
    /// Make a license denial (e.g. over the session cap) on a browser you launched yourself
    /// throw <see cref="CloakBrowserLicenseError"/> instead of a bare "Target closed" error.
    /// Pass the options <see cref="BuildLaunchOptionsAsync"/> returned and use the returned
    /// browser. Returns <paramref name="browser"/> unchanged when no license key was in play.
    /// </summary>
    public static IBrowser GuardBrowser(IBrowser browser, BrowserTypeLaunchOptions launchOptions) =>
        (IBrowser)LicenseGuard.Wrap(browser, DenialPathFrom(launchOptions));

    /// <summary>
    /// Map a failed <c>Chromium.LaunchAsync(opts)</c> to <see cref="CloakBrowserLicenseError"/> when
    /// the binary refused the license during launch (before <see cref="GuardBrowser"/> can run),
    /// or null for any other error:
    /// <c>catch (Exception ex) { throw CloakLauncher.LicenseErrorFrom(ex, opts) ?? ex; }</c>.
    /// .NET Playwright omits the exit code from its error, so this reads the launch's denial file.
    /// </summary>
    public static CloakBrowserLicenseError? LicenseErrorFrom(Exception ex, BrowserTypeLaunchOptions launchOptions) =>
        License.LicenseErrorFrom(ex, DenialPathFrom(launchOptions));

    /// <summary>
    /// Why the license refused the browser launched with <paramref name="launchOptions"/>
    /// (from <see cref="BuildLaunchOptionsAsync"/>), or null. Checks now, without a browser
    /// call. Handles from <see cref="LaunchAsync"/> etc. have <c>LicenseDenial()</c> instead.
    /// </summary>
    public static CloakBrowserLicenseError? LicenseDenial(BrowserTypeLaunchOptions launchOptions) =>
        DenialPathFrom(launchOptions) is { } path ? LicenseGuard.DenialError(path) : null;

    private static string? DenialPathFrom(BrowserTypeLaunchOptions launchOptions) =>
        launchOptions.Env?.FirstOrDefault(kv => kv.Key == License.LicenseStatusFileEnv).Value;

    // -----------------------------------------------------------------------
    // launch_context - returns a Context handle (browser owned)
    // -----------------------------------------------------------------------

    /// <summary>Launch a stealth browser and return a <see cref="CloakContextHandle"/> with common options pre-set.</summary>
    public static async Task<CloakContextHandle> LaunchContextAsync(LaunchContextOptions? options = null)
    {
        options ??= new LaunchContextOptions();

        // Resolve geoip before launch so resolved values flow to binary flags.
        var (timezone, locale, exitIp) = await MaybeResolveGeoIpAsync(
            options.GeoIp, options.Proxy, options.Timezone, options.Locale, options.Args).ConfigureAwait(false);
        var args = options.Args;
        args = MaybeAppendWebRtcExitIp(args, exitIp);

        var browserHandle = await LaunchAsync(new LaunchOptions
        {
            Headless = options.Headless,
            Proxy = options.Proxy,
            Args = args,
            StealthArgs = options.StealthArgs,
            Timezone = timezone,
            Locale = locale,
            ExtensionPaths = options.ExtensionPaths,
            LicenseKey = options.LicenseKey,
            BrowserVersion = options.BrowserVersion,
            ReleaseChannel = options.ReleaseChannel,
            // geoip already resolved above; don't re-resolve.
            GeoIp = false,
        }).ConfigureAwait(false);

        try
        {
            var ctxOptions = BuildContextOptions(options);
            // Create the internal context through the RAW browser and let the returned
            // CloakContextHandle license-guard it once (browserHandle.Browser is already
            // guarded, so going through it would double-wrap). The handle's guarded Context
            // surfaces a post-handshake denial on the first call through it.
            var context = await browserHandle.RawBrowser.NewContextAsync(ctxOptions).ConfigureAwait(false);

            var humanCfg = options.Humanize
                ? HumanConfigFactory.Resolve(options.HumanPreset, options.HumanConfig)
                : null;

            // The context handle owns the browser; reuse the same Playwright instance.
            return new CloakContextHandle(
                GetPlaywright(browserHandle), browserHandle.Browser, context, options.Humanize, humanCfg,
                browserHandle.DenialPath);
        }
        catch
        {
            await browserHandle.CloseAsync().ConfigureAwait(false);
            throw;
        }
    }

    // -----------------------------------------------------------------------
    // launch_persistent_context - returns a Context handle (no separate browser)
    // -----------------------------------------------------------------------

    /// <summary>Launch a stealth browser with a persistent profile; returns a <see cref="CloakContextHandle"/>.</summary>
    public static async Task<CloakContextHandle> LaunchPersistentContextAsync(
        string userDataDir, LaunchContextOptions? options = null)
    {
        options ??= new LaunchContextOptions();

        var launchOptions = await BuildLaunchOptionsAsync(new LaunchOptions
        {
            Headless = options.Headless,
            Proxy = options.Proxy,
            Args = Config.PersistentSeedArgs(userDataDir, options.StealthArgs, options.Args),
            StealthArgs = options.StealthArgs,
            Timezone = options.Timezone,
            Locale = options.Locale,
            GeoIp = options.GeoIp,
            ExtensionPaths = options.ExtensionPaths,
            LicenseKey = options.LicenseKey,
            BrowserVersion = options.BrowserVersion,
            ReleaseChannel = options.ReleaseChannel,
        }).ConfigureAwait(false);
        var denialPath = DenialPathFrom(launchOptions);

        CloakLog.Debug($"Launching persistent stealth Chromium (headless={options.Headless}, user_data_dir={userDataDir})");

        // Seed the Widevine CDM hint (Linux-only; no-op elsewhere).
        Widevine.SeedWidevineHint(userDataDir, launchOptions.ExecutablePath!);

        var playwright = await Playwright.CreateAsync().ConfigureAwait(false);
        // Only the launch is wrapped for license-error mapping (mirrors Python/JS).
        IBrowserContext context;
        try
        {
            var ctxLaunchOptions = new BrowserTypeLaunchPersistentContextOptions
            {
                ExecutablePath = launchOptions.ExecutablePath,
                Headless = launchOptions.Headless,
                Args = launchOptions.Args,
                IgnoreDefaultArgs = launchOptions.IgnoreDefaultArgs,
                Proxy = launchOptions.Proxy,
                Env = launchOptions.Env,
            };
            ApplyContextEmulation(ctxLaunchOptions, options);

            context = await playwright.Chromium.LaunchPersistentContextAsync(
                userDataDir, ctxLaunchOptions).ConfigureAwait(false);
        }
        catch (Exception ex)
        {
            playwright.Dispose();
            var lic = License.LicenseErrorFrom(ex, denialPath);
            if (lic is not null) throw lic;
            throw;
        }

        // Post-launch handle construction: a failure here is not a license issue,
        // but the context + Playwright still need tearing down.
        try
        {
            var humanCfg = options.Humanize
                ? HumanConfigFactory.Resolve(options.HumanPreset, options.HumanConfig)
                : null;
            return new CloakContextHandle(playwright, null, context, options.Humanize, humanCfg, denialPath);
        }
        catch
        {
            try { await context.CloseAsync().ConfigureAwait(false); }
            catch (Exception closeEx) { CloakLog.Warning($"context cleanup after post-launch failure failed: {closeEx.Message}"); }
            playwright.Dispose();
            throw;
        }
    }

    // -----------------------------------------------------------------------
    // GeoIP resolution
    // -----------------------------------------------------------------------

    /// <summary>Return the value of the first <c>--key=value</c> flag found in args, else null.</summary>
    private static string? GetFlagValue(List<string>? args, params string[] keys)
    {
        if (args == null)
            return null;
        foreach (var a in args)
            foreach (var k in keys)
                if (a.StartsWith(k + "=", StringComparison.Ordinal))
                    return a.Substring(k.Length + 1);
        return null;
    }

    /// <summary>
    /// Auto-fill timezone/locale from the egress IP when geoip is enabled. Returns
    /// (timezone, locale, exitIp). The exit IP is a free bonus used for WebRTC spoofing.
    /// With a proxy the egress IP is the proxy's exit IP; with no proxy it is the
    /// machine's own public IP, so geoip works proxy-free too.
    /// A timezone/locale set as a raw flag in args (--fingerprint-timezone, --lang,
    /// --fingerprint-locale) counts as explicit and is promoted so geoip leaves it alone.
    /// </summary>
    public static async Task<(string? Timezone, string? Locale, string? ExitIp)> MaybeResolveGeoIpAsync(
        bool geoip, object? proxy, string? timezone, string? locale, List<string>? args = null)
    {
        if (!geoip)
            return (timezone, locale, null);

        // Promote raw flags to explicit values so geoip doesn't clobber them.
        timezone ??= GetFlagValue(args, "--fingerprint-timezone");
        locale ??= GetFlagValue(args, "--lang", "--fingerprint-locale");

        // null when no proxy -> echo services resolve the machine's own public IP.
        string? proxyUrl = proxy != null ? ProxyResolver.ExtractProxyUrl(proxy) : null;

        // When both tz/locale are explicit, resolve the exit IP for WebRTC — but only
        // with a proxy. With no proxy the WebRTC IP would just be the real connection
        // IP the site already sees (a no-op), so skip the third-party echo call.
        if (timezone != null && locale != null)
        {
            string? exitIpOnly = proxyUrl != null
                ? await GeoIp.ResolveProxyExitIpAsync(proxyUrl).ConfigureAwait(false)
                : null;
            return (timezone, locale, exitIpOnly);
        }

        var (geoTz, geoLocale, exitIp) = await GeoIp.ResolveProxyGeoWithIpAsync(proxyUrl).ConfigureAwait(false);
        timezone ??= geoTz;
        locale ??= geoLocale;
        var missing = new List<string>();
        if (timezone == null) missing.Add("timezone");
        if (locale == null) missing.Add("locale");
        if (missing.Count > 0)
            throw new InvalidOperationException(
                $"GeoIP resolution failed: could not determine {string.Join(" and ", missing)}");
        return (timezone, locale, exitIp);
    }

    // -----------------------------------------------------------------------
    // WebRTC args
    // -----------------------------------------------------------------------

    /// <summary>Replace <c>--fingerprint-webrtc-ip=auto</c> with the resolved proxy exit IP.</summary>
    public static async Task<List<string>?> ResolveWebRtcArgsAsync(List<string>? args, object? proxy)
    {
        if (args == null || args.Count == 0)
            return args;
        int idx = args.FindIndex(a => a == "--fingerprint-webrtc-ip=auto");
        if (idx < 0)
            return args;

        string? proxyUrl = ProxyResolver.ExtractProxyUrl(proxy);
        var result = new List<string>(args);
        if (string.IsNullOrEmpty(proxyUrl))
        {
            CloakLog.Warning("--fingerprint-webrtc-ip=auto requires a proxy; removing flag");
            result.RemoveAt(idx);
            return result;
        }

        string? exitIp;
        try { exitIp = await GeoIp.ResolveProxyExitIpAsync(proxyUrl).ConfigureAwait(false); }
        catch (Exception)
        {
            CloakLog.Warning("Failed to resolve proxy exit IP for WebRTC spoofing; removing --fingerprint-webrtc-ip=auto");
            result.RemoveAt(idx);
            return result;
        }

        if (!string.IsNullOrEmpty(exitIp))
            result[idx] = $"--fingerprint-webrtc-ip={exitIp}";
        else
        {
            CloakLog.Warning("Could not resolve proxy exit IP for WebRTC spoofing; removing --fingerprint-webrtc-ip=auto");
            result.RemoveAt(idx);
        }
        return result;
    }

    private static List<string>? MaybeAppendWebRtcExitIp(List<string>? args, string? exitIp)
    {
        if (string.IsNullOrEmpty(exitIp))
            return args;
        bool alreadySet = args != null && args.Any(a => a.StartsWith("--fingerprint-webrtc-ip"));
        if (alreadySet)
            return args;
        var result = new List<string>(args ?? new List<string>())
        {
            $"--fingerprint-webrtc-ip={exitIp}",
        };
        return result;
    }

    // -----------------------------------------------------------------------
    // build_args
    // -----------------------------------------------------------------------

    /// <summary>
    /// Combine stealth args with user-provided args and locale/timezone flags.
    /// Deduplicates by flag key (everything before <c>=</c>).
    /// Priority: stealth defaults &lt; user args &lt; dedicated params (timezone/locale).
    /// </summary>
    public static List<string> BuildArgs(
        bool stealthArgs,
        List<string>? extraArgs,
        string? timezone = null,
        string? locale = null,
        bool headless = true,
        List<string>? extensionPaths = null,
        bool startMaximized = false)
    {
        // Preserve insertion order while deduping by key.
        var seen = new Dictionary<string, string>();
        var order = new List<string>();

        void Set(string key, string value)
        {
            if (seen.ContainsKey(key))
                CloakLog.Debug($"Arg override: {seen[key]} -> {value}");
            else
                order.Add(key);
            seen[key] = value;
        }

        if (stealthArgs)
        {
            foreach (var arg in Config.GetDefaultStealthArgs())
                Set(arg.Split('=', 2)[0], arg);
        }

        // GPU blocklist bypass in headed mode (all platforms) or on Windows (all modes).
        if (!headless || RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            Set("--ignore-gpu-blocklist", "--ignore-gpu-blocklist");

        if (extraArgs != null)
        {
            foreach (var arg in extraArgs)
                Set(arg.Split('=', 2)[0], arg);
        }

        if (!string.IsNullOrEmpty(timezone))
            Set("--fingerprint-timezone", $"--fingerprint-timezone={timezone}");

        if (!string.IsNullOrEmpty(locale))
        {
            Set("--lang", $"--lang={locale}");
            Set("--fingerprint-locale", $"--fingerprint-locale={locale}");
        }

        if (extensionPaths != null && extensionPaths.Count > 0)
        {
            var absPaths = extensionPaths.Select(Path.GetFullPath);
            string extVal = string.Join(",", absPaths);
            Set("--load-extension", $"--load-extension={extVal}");
            Set("--disable-extensions-except", $"--disable-extensions-except={extVal}");
        }

        // Open maximized (real Chrome overwhelmingly runs maximized) so the window
        // fills the spoofed screen. Skipped if the caller chose a window geometry.
        if (startMaximized
            && !seen.ContainsKey("--start-maximized")
            && !seen.ContainsKey("--window-size")
            && !seen.ContainsKey("--window-position"))
        {
            Set("--start-maximized", "--start-maximized");
        }

        return order.Select(k => seen[k]).ToList();
    }

    // -----------------------------------------------------------------------
    // Windows-font mismatch warning (Linux only)
    //
    // On Linux the binary spoofs the Windows platform by default, but fonts come
    // from the host OS. A font-less Linux box contradicts the Windows claim and
    // font-fingerprinting anti-bot systems flag the mismatch. Warn once per
    // environment. See docs/chrome40-fpjs-font-minimum-set-investigation.md.
    // -----------------------------------------------------------------------

    // Windows OS fonts — ship with Windows itself, so their absence on a
    // Windows-spoofing Linux host degrades results. The two monospace fonts
    // (Consolas + Courier New) are part of the recommended set so the generic
    // `monospace` family resolves to a Windows font. See issue #395.
    internal static readonly string[] WindowsFontTells =
    {
        "Segoe UI", "Segoe UI Light", "Calibri", "Marlett", "MS UI Gothic",
        "Franklin Gothic", "Consolas", "Courier New",
    };

    // MS Office supplemental fonts, installed as one atomic block by every Office
    // install. A browser can only report fonts that are installed, so `info`
    // nudges to install the pack when it is incomplete.
    internal static readonly string[] OfficeFontTells =
    {
        "MT Extra", "Century", "Century Gothic", "MS Reference Specialty",
        "Wingdings 2", "Wingdings 3", "Book Antiqua", "Bookshelf Symbol 7",
        "Monotype Corsiva", "Bookman Old Style",
    };

    // macOS OS fonts — the core set present on essentially every real Mac. Their
    // absence on a macOS-spoofing Linux host degrades results, just as a Windows-
    // spoofing host needs the Windows set above. Several entries (Arial, Georgia,
    // Times New Roman, Courier New, Tahoma) also ship on a Windows box, so a
    // partial count off-Mac is normal.
    internal static readonly string[] MacFontTells =
    {
        "Apple Color Emoji", "Arial", "Arial Narrow", "Arial Unicode MS",
        "Comic Sans MS", "Courier", "Courier New", "Georgia", "Gill Sans",
        "Helvetica", "Helvetica Neue", "Impact", "Menlo", "Microsoft Sans Serif",
        "Monaco", "Tahoma", "Times New Roman", "Trebuchet MS", "Webdings",
        "Wingdings",
    };

    internal static bool _fontWarningChecked;

    // Windows has no fc-list. GDI family names, not the Fonts registry key: the
    // registry omits hidden system fonts such as Marlett.
    private const string WindowsFontListPs =
        "Add-Type -AssemblyName System.Drawing; " +
        "(New-Object System.Drawing.Text.InstalledFontCollection).Families.Name";

    /// <summary>
    /// Count how many tell-tale fonts are installed, via fc-list (PowerShell on
    /// Windows). Returns the number present (0..tells.Length), or null if it
    /// can't be determined (lister missing or errored). Callers must NOT treat
    /// null as zero — null means "unknown", 0 means "genuinely none installed".
    /// </summary>
    internal static int? CountFontsPresent(string[] tells)
    {
        string output;
        bool windows = RuntimeInformation.IsOSPlatform(OSPlatform.Windows);
        // PowerShell cold start alone can take ~2s, hence the longer timeout.
        int timeoutMs = windows ? 15000 : 5000;
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = windows ? "powershell" : "fc-list",
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            if (windows)
            {
                psi.ArgumentList.Add("-NoProfile");
                psi.ArgumentList.Add("-Command");
                psi.ArgumentList.Add(WindowsFontListPs);
            }
            using var proc = new Process { StartInfo = psi };
            if (!proc.Start()) return null;
            // Drain both streams concurrently so a full stderr buffer can't block
            // the stdout read, and bound the WHOLE probe with the 5s ceiling
            // (a synchronous ReadToEnd would run unbounded before WaitForExit).
            var stdoutTask = proc.StandardOutput.ReadToEndAsync();
            _ = proc.StandardError.ReadToEndAsync();
            if (!proc.WaitForExit(timeoutMs))
            {
                try { proc.Kill(); } catch { /* best-effort */ }
                return null;
            }
            // Process exited within budget; the read completes once stdout closes.
            // Bound the join too in case the stream lingers after exit.
            if (!stdoutTask.Wait(1000)) return null;
            output = stdoutTask.Result;
            if (proc.ExitCode != 0) return null;
        }
        catch
        {
            return null;
        }
        var listing = output.ToLowerInvariant();
        return tells.Count(f => listing.Contains(f.ToLowerInvariant()));
    }

    /// <summary>
    /// True if ALL Windows OS fonts are installed, false if any are missing, null
    /// if unknown. Strict: a partial set is treated as incomplete, since the font
    /// install is atomic and a missing font degrades the Windows persona.
    /// </summary>
    internal static bool? WindowsFontsPresent()
    {
        var n = CountFontsPresent(WindowsFontTells);
        return n is null ? null : n == WindowsFontTells.Length;
    }

    /// <summary>
    /// Warn once when spoofing Windows on a Linux host without the full Windows
    /// font set. Best-effort and silent on error — never throws. Gated by an
    /// in-process flag plus a cache-dir marker so it fires at most once per
    /// environment. Suppress entirely with CLOAKBROWSER_SUPPRESS_FONT_WARNING.
    /// </summary>
    internal static void MaybeWarnWindowsFonts(IReadOnlyList<string> chromeArgs)
    {
        if (_fontWarningChecked) return;
        _fontWarningChecked = true;
        try
        {
            if (!string.IsNullOrEmpty(Environment.GetEnvironmentVariable("CLOAKBROWSER_SUPPRESS_FONT_WARNING"))) return;
            if (!RuntimeInformation.IsOSPlatform(OSPlatform.Linux)) return;
            // Effective platform = the last --fingerprint-platform in the final argv
            // (BuildArgs dedups, so at most one). null => no Windows spoof.
            string? effectivePlatform = null;
            const string prefix = "--fingerprint-platform=";
            foreach (var arg in chromeArgs)
            {
                if (arg.StartsWith(prefix, StringComparison.Ordinal))
                    effectivePlatform = arg.Substring(prefix.Length).Trim().ToLowerInvariant();
            }
            if (effectivePlatform != "windows") return;
            var marker = Path.Combine(Config.GetCacheDir(), ".font_warning_shown");
            if (File.Exists(marker)) return;
            var present = WindowsFontsPresent();
            if (present != false) return; // true (full set) or null (undeterminable)
            CloakLog.Warning(
                "[cloakbrowser] Incomplete Windows font set - installing the full " +
                "set is strongly advised for best results when spoofing Windows on " +
                "Linux. https://github.com/CloakHQ/cloakbrowser#font-setup-on-linux " +
                "(silence: CLOAKBROWSER_SUPPRESS_FONT_WARNING=1)");
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(marker)!);
                File.WriteAllText(marker, "");
            }
            catch (IOException) { /* non-fatal */ }
        }
        catch
        {
            // Best-effort — never throw from a warning.
        }
    }

    // -----------------------------------------------------------------------
    // Context option helpers
    // -----------------------------------------------------------------------

    private static BrowserNewContextOptions BuildContextOptions(LaunchContextOptions options)
    {
        var ctx = new BrowserNewContextOptions();
        if (!string.IsNullOrEmpty(options.UserAgent))
            ctx.UserAgent = options.UserAgent;

        // No emulation: headed, the page tracks the real window; headless, the
        // binary reports coherent dimensions itself.
        ctx.ViewportSize = ViewportSize.NoViewport;

        if (!string.IsNullOrEmpty(options.ColorScheme))
            ctx.ColorScheme = ParseColorScheme(options.ColorScheme);
        if (!string.IsNullOrEmpty(options.StorageStatePath))
            ctx.StorageStatePath = options.StorageStatePath;
        return ctx;
    }

    private static void ApplyContextEmulation(
        BrowserTypeLaunchPersistentContextOptions ctx, LaunchContextOptions options)
    {
        if (!string.IsNullOrEmpty(options.UserAgent))
            ctx.UserAgent = options.UserAgent;

        // No emulation: headed, the page tracks the real window; headless, the
        // binary reports coherent dimensions itself.
        ctx.ViewportSize = ViewportSize.NoViewport;

        if (!string.IsNullOrEmpty(options.ColorScheme))
            ctx.ColorScheme = ParseColorScheme(options.ColorScheme);
    }

    private static ColorScheme ParseColorScheme(string s) => s.ToLowerInvariant() switch
    {
        "light" => ColorScheme.Light,
        "dark" => ColorScheme.Dark,
        "no-preference" => ColorScheme.NoPreference,
        _ => ColorScheme.Light,
    };

    // Access the private Playwright instance of a browser handle via reflection-free shim.
    // CloakBrowserHandle exposes the browser; we need the same IPlaywright for the context
    // handle. Stored when we created it - expose through an internal accessor.
    private static IPlaywright GetPlaywright(CloakBrowserHandle handle) => handle.PlaywrightInstance;
}
