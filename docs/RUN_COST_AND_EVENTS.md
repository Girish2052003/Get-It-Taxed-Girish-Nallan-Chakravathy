# Choosing an event date and a model spending limit

## Which day does this figure belong to?

A source may record more than one event for a single transaction. For example, an order and an invoice can fall in different months. When more than one field could define the timeline, choose the date column and, for ambiguous dates, its format. Check the selected field in the result and in the exported Overview. The app clears a draft field selection on source change. A completely empty alternative field does not require another choice.

## Set a limit for a new audit

In Runtime, enter both the maximum USD amount for the audit and the highest USD price per million tokens. Use decimal points. For the rate, use an upper bound covering all possible input, output, reasoning and replacement model rates in every applicable tier. Check the current prices before starting. Enter zero for the amount to stop model requests. Leave both fields empty to use the usual request, time and token limits alone. Removing a saved limit requires an explicit action. A runtime reset leaves the limit in place.

The app rounds the resulting token allowance down and uses the smaller of this allowance and the existing run token limit. For example, an amount of 2.50 and a maximum rate of 5 give 500,000 units before the existing limit is applied. These example numbers are arbitrary. They do not describe a provider's prices.

For a priced generation the app reserves the UTF-8 bytes of the complete serialized request, its maximum output allowance and 512 extra units for framing before transmission. The same run ledger covers retries, failed transports, workers and model switches. A refusal sends no inference request. A fresh audit has its own budget.

This is a conservative allowance for supported single-response text requests. It relies on the rate supplied by the user and a byte-based token estimate. It cannot cover external purchases, previous runs, hidden fees, image or audio charges, taxes, price changes or separate account activity. Use provider billing controls for those charges. Custom HTTP adapters and unpriced advanced options require a separate pricing contract. Usage records and cached-token counts are diagnostic. Only the provider can supply a final invoice.

## Structured responses

When structured responses are enabled on a directly selected OpenAI Chat or Responses profile, the app sends compatible closed schemas once through the structured decoder. It retains all evidence and checks returned JSON locally. Other contracts keep the prompt description and their existing provider mapping. A model's answer cannot authorize financial publication on its own.
