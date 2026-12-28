using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;
using Valinor.Projects;

internal static class SkyfallBridge
{
    const string Owner = "skyfall", Format = "redpoint-aircraft/1", Release = "0.1.0";
    const long Limit = 512L << 20;
    static readonly JsonSerializerOptions Json = new() {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase, AllowDuplicateProperties = false
    };
    sealed record Transfer(string Action, string? Source, string? Expected, string? Output,
        Guid? Id, Guid? Revision, string? Payload, string? Hash, string? Name);

    static void Reply(object value) => Console.WriteLine(JsonSerializer.Serialize(value, Json));
    static string Digest(Stream data) => Convert.ToHexStringLower(SHA256.HashData(data));
    static bool IsFlight(Document d) => d.Owner == Owner && d.Format == Format;

    static string Local(string? path, string extension)
    {
        if (path == null || !Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") ||
            !Path.GetExtension(path).Equals(extension, StringComparison.OrdinalIgnoreCase) ||
            path.AsSpan(2).Contains(':') || new DriveInfo(Path.GetPathRoot(path)!).DriveType == DriveType.Network)
            throw new IOException($"Choose a local {extension} file.");
        return Path.GetFullPath(path);
    }

    static void Exchange(Transfer job, string scratch)
    {
        var create = job.Action == "create";
        var list = job.Action == "list";
        var store = new ChunkStore(scratch);
        var path = create ? null : Local(job.Source, ".valinor");
        using var file = path == null ? null : File.OpenRead(path);
        var pin = file == null ? null : Digest(file);
        if (!list && !create && pin != job.Expected)
            throw new InvalidDataException("Project changed. Refresh its document list.");
        var state = path == null ? ProjectState.New(Guid.NewGuid(), "Flight study") :
            Portable.Open(path, list ? null : store).Project;
        var docs = job.Revision is Guid rev
            ? state.History.Single(r => r.Id == rev).Documents : state.Documents;
        if (list)
        {
            Reply(new { snapshot = pin, project = state.Id, state.Generation,
                documents = docs.Select(d => new { d.Id, d.Name, d.Owner, d.Format, d.Sequence,
                    d.Data.Bytes, sha256 = d.Data.Digest.ToLowerInvariant(), supported = IsFlight(d) }),
                history = state.History.Select(r => new { r.Id, r.Name }) });
            return;
        }
        if (job.Action is "extract" or "helix")
        {
            var item = docs.Single(d => d.Id == job.Id);
            bool helix = job.Action == "helix";
            bool supported = helix ? item.Owner == "helix" && item.Format == "prism-project/v1" : IsFlight(item);
            if (!supported || item.Data.Bytes <= 0 || item.Data.Bytes > (helix ? 16L << 20 : Limit))
                throw new InvalidDataException("Choose a compatible document within the transfer limit.");
            var dest = Local(job.Output, helix ? ".helix" : ".redpoint");
            using var target = new FileStream(dest, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            store.CopyTo(item.Data, target);
            Reply(new { sha256 = item.Data.Digest.ToLowerInvariant() });
            return;
        }
        if (job.Action is not ("create" or "add" or "revise") || job.Revision != null)
            throw new InvalidDataException("Only current documents can be edited.");
        var output = Local(job.Output, ".valinor");
        using var input = File.OpenRead(Local(job.Payload, ".redpoint"));
        if (input.Length is <= 0 or > Limit || Digest(input) != job.Hash)
            throw new InvalidDataException("Flight document changed.");
        input.Position = 0;
        var content = store.Put(input);
        Document flight;
        Document[] next;
        if (job.Action == "revise")
        {
            var old = docs.Single(d => d.Id == job.Id && IsFlight(d));
            flight = old with { Producer = Release, Sequence = checked(old.Sequence + 1), Data = content };
            next = docs.Select(d => d.Id == old.Id ? flight : d).ToArray();
        }
        else
        {
            flight = new(Guid.NewGuid(), job.Name ?? "Aircraft.redpoint", Owner, Format, Release, 0, content);
            next = [.. docs, flight];
        }
        if (!create)
        {
            var saved = new Revision(Guid.NewGuid(), state.Parent, "Before REDPOINT " + job.Action, DateTimeOffset.UtcNow, docs);
            state = state with { History = [.. state.History, saved], Parent = saved.Id };
        }
        state = state with { Documents = next, Generation = checked(state.Generation + 1) };
        Portable.WriteNew(output, Snapshot.Pin(state), store);
        using var check = File.OpenRead(output);
        Reply(new { snapshot = Digest(check), project = state.Id, document = flight.Id, flight.Sequence, state.Generation });
    }

    static int Run(string mode)
    {
        var folder = AppContext.BaseDirectory;
        var binding = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(folder, "python.json")), Json);
        var python = Local(binding.GetProperty("Path").GetString(), ".exe");
        if (!Path.GetFileName(python).Equals("python.exe", StringComparison.OrdinalIgnoreCase))
            throw new IOException("Stage the bridge with a local Python interpreter.");
        using var held = File.OpenRead(python);
        if (Digest(held) != binding.GetProperty("Sha256").GetString())
            throw new IOException("The selected Python installation changed. Stage the package again.");
        var info = new ProcessStartInfo(python) {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = mode == "--workbench",
            RedirectStandardOutput = true, RedirectStandardError = true,
            ArgumentList = { "-I", "-B", "-u", Path.Combine(folder, "linked.py"), mode }
        };
        info.Environment.Remove("PYTHONHOME");
        info.Environment.Remove("PYTHONPATH");
        using var child = Process.Start(info) ?? throw new IOException("REDPOINT did not start.");
        static async Task Forward(Stream source, Stream destination)
        {
            var block = new byte[16384];
            int count;
            while ((count = await source.ReadAsync(block)) > 0)
            {
                await destination.WriteAsync(block.AsMemory(0, count));
                await destination.FlushAsync();
            }
        }
        var output = Task.Run(() => Forward(child.StandardOutput.BaseStream, Console.OpenStandardOutput()));
        var errors = Task.Run(() => Forward(child.StandardError.BaseStream, Console.OpenStandardError()));
        if (info.RedirectStandardInput)
            _ = Task.Run(async () =>
            {
                using var input = child.StandardInput.BaseStream;
                try { await Forward(Console.OpenStandardInput(), input); }
                catch (IOException) { /* Worker exited before the host closed its pipe. */ }
            });
        child.WaitForExit();
        Task.WaitAll(output, errors);
        return child.ExitCode;
    }

    public static int Main(string[] args)
    {
        try
        {
            if (args is ["--workbench" or "--probe" or "--standalone"]) return Run(args[0]);
            if (args is not ["--exchange"]) throw new ArgumentException("Choose --workbench, --probe, --standalone or --exchange.");
            var job = JsonSerializer.Deserialize<Transfer>(Console.OpenStandardInput(), Json)
                ?? throw new InvalidDataException("Missing project request.");
            var scratch = Directory.CreateTempSubdirectory("skyfall-");
            try { Exchange(job, scratch.FullName); }
            finally { scratch.Delete(true); }
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex is InvalidOperationException ? "Unknown document or revision." : ex.Message);
            return 1;
        }
    }
}
