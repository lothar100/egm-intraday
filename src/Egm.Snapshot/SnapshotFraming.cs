using System.Buffers.Binary;

namespace Egm.Snapshot;

public enum FrameReadStatus { Message, EndOfStream, TruncatedHeader, TruncatedPayload, InvalidSize }

/// <summary>Finite local pipe framing. This does not authenticate or connect to any endpoint.</summary>
public static class SnapshotFraming
{
    public const int MaximumSnapshots = 1002; // Genesis, at most 1000 actions, completion.

    public static (FrameReadStatus Status, byte[]? Bytes) Read(Stream input)
    {
        Span<byte> header = stackalloc byte[4];
        int n = input.ReadAtLeast(header, header.Length, throwOnEndOfStream: false);
        if (n == 0) return (FrameReadStatus.EndOfStream, null);
        if (n != header.Length) return (FrameReadStatus.TruncatedHeader, null);
        uint length = BinaryPrimitives.ReadUInt32BigEndian(header);
        if (length is < 1 or > SnapshotCodec.ByteLimit) return (FrameReadStatus.InvalidSize, null);
        var bytes = new byte[length];
        return input.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false) == bytes.Length
            ? (FrameReadStatus.Message, bytes) : (FrameReadStatus.TruncatedPayload, null);
    }

    public static void Write(Stream output, byte[] bytes)
    {
        if (bytes.Length is < 1 or > SnapshotCodec.ByteLimit)
            throw new InvalidDataException("Snapshot pipe frame size.");
        Span<byte> header = stackalloc byte[4];
        BinaryPrimitives.WriteUInt32BigEndian(header, (uint)bytes.Length);
        output.Write(header);
        output.Write(bytes);
        output.Flush();
    }
}
