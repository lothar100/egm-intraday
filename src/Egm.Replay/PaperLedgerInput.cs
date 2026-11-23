namespace Egm.Replay;

internal static class PaperLedgerInput
{
    private const int ByteLimit = 8 * 1024 * 1024;

    public static MemoryStream OpenSnapshot(string path)
    {
        using var file = File.OpenRead(path);
        var buffer = new byte[ByteLimit + 1];
        int length = file.ReadAtLeast(buffer, buffer.Length, throwOnEndOfStream: false);
        if (length > ByteLimit)
            throw new InvalidDataException("ledgerByteLimit exceeded.");
        return new MemoryStream(buffer, 0, length, writable: false, publiclyVisible: true);
    }
}
