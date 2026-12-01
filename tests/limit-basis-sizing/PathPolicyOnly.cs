using Egm.LimitBasisSizingBuild;

if (args.Length < 3) return 3;
Console.WriteLine(PathPolicy.Check(args[0], args[1], args[2..]) ? "admitted" : "refused");
return 0;
