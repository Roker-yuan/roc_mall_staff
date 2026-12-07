export enum ShopLoginState {
  Unbound = 'unbound',
  Requested = 'requested',
  Open = 'open',
  Connected = 'connected',
  Required = 'required',
}

export enum ShopBindingState {
  Queued = 'queued',
  Opening = 'opening',
  WaitingScan = 'waiting_scan',
  Identifying = 'identifying',
  Checking = 'checking',
  Succeeded = 'succeeded',
  Duplicate = 'duplicate',
  Failed = 'failed',
}

export enum ShopRunState {
  Queued = 'queued',
  Running = 'running',
  WaitingExportPassword = 'waiting_export_password',
  WaitingPlatformDownload = 'waiting_platform_download',
  WaitingLogin = 'waiting_login',
  Succeeded = 'succeeded',
  Failed = 'failed',
}

export enum ShopReportKind {
  Orders = 'orders',
  Refunds = 'refunds',
  Products = 'product_ranking',
  Content = 'marketing_content',
  SitewideCostRatio = 'marketing_sitewide_cost_ratio',
  QuickAccountantOrders = 'quick_accountant_orders',
  DouyinProductList = 'douyin_product_list',
  DouyinAllianceOrders = 'douyin_alliance_orders',
  DouyinLeaderData = 'douyin_leader_data',
  JDOrders = 'jd_orders',
  JDShangzhiProducts = 'jd_shangzhi_products',
  JDShangzhiProductsSPU = 'jd_shangzhi_products_spu',
  PinduoduoProducts = 'pinduoduo_products',
  PinduoduoPromotion = 'pinduoduo_promotion',
  PinduoduoFunds = 'pinduoduo_funds',
}
export enum ShopPlatform {
  Tmall = 'tmall',
  Douyin = 'douyin',
  JD = 'jd',
  Pinduoduo = 'pinduoduo',
}
