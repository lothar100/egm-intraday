using System.Text;
using Egm.Replay;

if(args.Length!=2)return 2;
var scenario=PaperScenario.Load(args[0],args[1]);
using var writer=new StreamWriter(Console.OpenStandardOutput(),new UTF8Encoding(false));
new PaperOrderProcessor(new PaperLedger(writer),18).Run(scenario,new QuoteReplayReader(250),250);
return 0;
