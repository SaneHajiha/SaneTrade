#property strict
#property script_show_inputs

input string InpSymbol = "XAUUSD.p";
input datetime InpBrokerLabel = D'2026.03.16 12:00';
input int InpMinutes = 60;

void OnStart()
{
   if(InpSymbol != "XAUUSD.p" || InpMinutes < 1 || InpMinutes > 60)
      return;
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO
      || AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) != 0
      || TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) != 0)
   {
      Print("SaneTrade history probe blocked by account or terminal flags");
      return;
   }
   string server = AccountInfoString(ACCOUNT_SERVER);
   StringToLower(server);
   if(StringFind(server,"chief") < 0)
      return;
   ulong first = (ulong)InpBrokerLabel * 1000;
   ulong last = first + (ulong)InpMinutes * 60000 - 1;
   MqlTick sample[];
   ResetLastError();
   int count = CopyTicksRange(InpSymbol,sample,COPY_TICKS_ALL,first,last);
   int failure = GetLastError();
   string name = "SaneTrade_MarchReadOnly_" + IntegerToString((long)TimeGMT()) + "_"
                 + IntegerToString((long)GetTickCount64()) + ".csv";
   if(FileIsExist(name,FILE_COMMON))
      return;
   int file = FileOpen(name,FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON,',');
   if(file == INVALID_HANDLE)
   {
      Print("SaneTrade cannot create private probe output");
      return;
   }
   int valid = 0;
   FileWrite(file,"native_msc","bid","ask","last","volume","volume_real","flags");
   for(int index=0; index<count; index++)
   {
      if((ulong)sample[index].time_msc < first || (ulong)sample[index].time_msc > last)
         continue;
      FileWrite(file,sample[index].time_msc,DoubleToString(sample[index].bid,8),
                DoubleToString(sample[index].ask,8),DoubleToString(sample[index].last,8),
                sample[index].volume,DoubleToString(sample[index].volume_real,8),
                sample[index].flags);
      valid++;
   }
   FileClose(file);
   Print("SaneTrade March private export completed. API result=",count,
         " in-range rows=",valid," last-error=",failure);
}
