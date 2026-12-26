#property strict
#property script_show_inputs
input string InpSymbol = "XAUUSD.p";
input int InpBars = 1200;

void OnStart()
{
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO
      || AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) != 0
      || !TerminalInfoInteger(TERMINAL_CONNECTED))
   {
      Print("SaneTrade S1 requires a connected read-only demo terminal");
      return;
   }

   if(StringFind(InpSymbol, "XAUUSD") != 0 || InpBars < 1014 || InpBars > 5000)
      return;
   if(SymbolInfoDouble(InpSymbol,SYMBOL_TRADE_TICK_SIZE) <= 0.0)
      return;

   string name = "SaneTrade_S1_" + IntegerToString((long)TimeGMT()) + "_"
      + IntegerToString((long)GetTickCount64()) + ".csv";
   int out = FileOpen(name, FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON, ',');
   if(out == INVALID_HANDLE)
   {
      Print("SaneTrade S1 could not create the private exporter file");
      return;
   }

   datetime server = TimeTradeServer(), utc = TimeGMT();
   FileWrite(out, "clock", (long)server, (long)utc, (long)TimeCurrent(), (long)(server-utc));
   FileWrite(out, "instrument", InpSymbol, SymbolInfoInteger(InpSymbol,SYMBOL_DIGITS),
      SymbolInfoDouble(InpSymbol,SYMBOL_TRADE_TICK_SIZE),
      SymbolInfoDouble(InpSymbol,SYMBOL_TRADE_CONTRACT_SIZE));
   for(int day=0; day<7; ++day)
   {
      for(uint session=0; session<32; ++session)
      {
         datetime starts, ends;
         if(!SymbolInfoSessionTrade(InpSymbol,(ENUM_DAY_OF_WEEK)day,session,starts,ends))
            break;
         FileWrite(out, "trade_session", day, session, (long)starts, (long)ends);
      }
   }

   int atr = iATR(InpSymbol,PERIOD_H4,14);
   if(atr != INVALID_HANDLE)
   {
      double values[];
      MqlRates bars[];
      ArraySetAsSeries(values,true);
      ArraySetAsSeries(bars,true);
      int nx = -1, ny = -1;
      for(int wait=0; wait<12 && !IsStopped(); ++wait)
      {
         nx = CopyBuffer(atr,0,1,InpBars,values);
         ny = CopyRates(InpSymbol,PERIOD_H4,1,InpBars,bars);
         if(nx >= InpBars && ny >= InpBars)
            break;
         Sleep(250);
      }
      int count = nx < ny ? nx : ny;
      FileWrite(out, "atr_closed_count", count);
      for(int bar=0; bar<count; ++bar)
         FileWrite(out, "atr_h4", (long)bars[bar].time, bars[bar].high,
            bars[bar].low, bars[bar].close, values[bar]);
      IndicatorRelease(atr);
   }
   MqlCalendarValue events[];
   ResetLastError();
   int calendar = CalendarValueHistory(events,server,server+172800,NULL,"USD");
   FileWrite(out, "calendar_summary", calendar, GetLastError());
   FileClose(out);
   Print("SaneTrade S1 private export completed");
}
