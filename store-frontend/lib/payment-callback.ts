/**
 * Digipay, SnappPay, SEP and TorobPay send the browser back with a POST. This maps
 * their fields to the query string of /payment/result. Status is only a hint: the backend asks the
 * gateway directly before an order is marked as paid.
 */
const SUCCESS_VALUES = ["OK", "SUCCESS"];

export function paymentResultPath(params: URLSearchParams): string {
  const reservation = params.get("ResNum");
  const callbackAuthority = params.get("authority");
  if (reservation?.startsWith("sep-") || callbackAuthority?.startsWith("sep-")) {
    if (!reservation?.startsWith("sep-") || (callbackAuthority && callbackAuthority !== reservation)) {
      return "/payment/result";
    }
    const refNum = params.get("RefNum");
    const paid = params.get("State") === "OK" && params.get("Status") === "2";
    if (paid && !refNum) return "/payment/result";

    const query = new URLSearchParams({ Authority: reservation, Status: paid ? "OK" : "NOK" });
    if (paid && refNum) query.set("TrackingCode", refNum);
    return `/payment/result?${query.toString()}`;
  }

  const transactionId = params.get("transactionId");
  if (callbackAuthority?.startsWith("torobpay-") || transactionId?.startsWith("torobpay-")) {
    if (!transactionId?.startsWith("torobpay-") || (callbackAuthority && callbackAuthority !== transactionId)) {
      return "/payment/result";
    }
    const query = new URLSearchParams({ Authority: transactionId, Status: params.get("state") === "OK" ? "OK" : "NOK" });
    return `/payment/result?${query.toString()}`;
  }

  const authority = params.get("authority") ?? params.get("providerId") ?? transactionId;
  if (!authority) return "/payment/result";

  // No explicit outcome is treated as OK so a paid order isn't cancelled; verification decides.
  const outcome = (params.get("result") ?? params.get("state") ?? "OK").toUpperCase();
  const query = new URLSearchParams({ Authority: authority, Status: SUCCESS_VALUES.includes(outcome) ? "OK" : "NOK" });

  const trackingCode = params.get("trackingCode");
  const type = params.get("type");
  if (trackingCode) query.set("TrackingCode", trackingCode);
  if (type) query.set("Type", type);
  return `/payment/result?${query.toString()}`;
}
