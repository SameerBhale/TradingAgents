"""Index option BUYING for Nifty, Bank Nifty and Sensex: backtested intraday setups and live alerts.

    data      5-minute index + India VIX bars (Upstox, free, from Jan 2022), live 1-minute bars
    calendar  weekly / monthly expiry dates per index, with their history (Thursday -> Tuesday ...)
    pricing   Black-Scholes premium and Greeks; IV = India VIX x a ratio fitted on NSE bhavcopy
    strategies the setups (one code path for backtest and live)
    backtest  simulates buying the option on each signal: theta, IV, costs, slippage
    live      option chain (NSE / BSE), today's plan, the watch loop and its alerts
"""
