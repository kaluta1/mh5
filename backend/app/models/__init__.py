# Import all models to ensure they are registered with SQLAlchemy
from .user import User, Role, Permission, role_permissions
from .transaction import UserTransaction, Wallet
from .kyc import KYCVerification, KYCDocument, KYCAuditLog, KycSettings
from .voting import Vote, VoteSession, MyFavorites, ContestComment, ContestLike, PageView, ContestantReaction, ContestantShare, ReactionType
from .geography import Continent, Region, Country, City
from .dsp import DSPWallet, DSPTransaction, DSPExchangeRate, DigitalProduct, DigitalPurchase, ProductReview
from .contests import ContestType, ContestCategory, ContestSeason, ContestStage, Contestant, ContestSubmission, ContestantRanking, ContestantSeason, ContestSeasonLink, TopHigh5Result
from .clubs import FanClub, ClubAdmin, ClubMembership, ClubWallet, ClubTransaction, TransactionApproval, ClubContent, ClubContentComment, ClubContentLike
from .affiliate import AffiliateTree, CommissionRate, AffiliateCommission, ReferralLink, ReferralClick, FoundingMember, RevenueShare
from .advertising import AdCampaign, AdCreative, AdPlacement, AdImpression, AdClick, AdRevenueShare, AdBudgetTransaction, AdPerformanceMetrics
from .accounting import ChartOfAccounts, JournalEntry, JournalLine, FinancialReport, RevenueTransaction, TaxConfiguration, AuditTrail
from .founding_pool import FoundingPoolSnapshot, FoundingPoolSnapshotLine
from .fmr import MemberFmpLedger, MemberFmpBalance
from .media import Media
from .contest import Contest, ContestTemplate, Location, ContestEntry, ContestVote
from .category import Category
from .prize import Prize, PrizeWinner, Commission
from .comment import Comment, Like, Report
from .follow import Follow, Affiliation, ReferralCode
from .vote_ranking import UserVoteRanking
from .search_history import SearchHistory
from .notification import Notification, NotificationType
from .invitation import Invitation, InvitationStatus
from .payment import PaymentMethod, ProductType, Deposit, PaymentMethodCategory, CryptoNetwork, DepositStatus
from .post import Post, PostMedia, PostComment, PostReaction, PostCommentReaction, PostShare, PostType, PostVisibility, ReactionType
from .social_group import SocialGroup, GroupMember, GroupJoinRequest, GroupMessage, MessageReadReceipt, GroupType, GroupMemberRole, MessageType, MessageStatus
from .feed import Feed
from .private_message import PrivateConversation, ConversationParticipant, PrivateMessage, PrivateMessageReadReceipt, GroupInvitation, ConversationType, PrivateMessageStatus
from .contact_message import ContactMessage
from .newsletter import NewsletterSubscription
from .login_log import LoginLog
from .user_encryption_keys import UserEncryptionKeys
from .round import Round
from .referral_share import ReferralShareLink, ReferralShareClick, ReferralShareConversion
from .business_model import (
    BusinessModelVersion, RevenuePolicy, RevenueRecognition, ReferralPoolConfig, ReferralPoolMembership,
    ReferralPoolAssignment, ReferralPoolMigrationRun, LeadersPeriod, LeadersAllocationLine,
    MarketOrder, MarketOrderEvent, MarketDispute, MarketListing, AffiliateRateQualification,
    MarketListingEvent, MarketListingImage, MarketOrderRequest,
    ReferralPoolPurchase, ReferralPoolUnit, ReferralPoolRound, ReferralPoolRoundSlot, ReferralPoolPending,
    ReferralPoolEvent, ReferralPoolRiskReview, ReferralPoolRefundRecord,
)
from .age_policy import AgePolicy
from .age_safety import UserAgeProfile, DobChangeRecord, AgeSafetyEvent, ChildSafetyEnforcement
from .guardian import Guardian, GuardianRelationship, GuardianConsent, PendingRegistration, UserPrivacyPreference
from .contest_eligibility import ContestAgeEligibility, CategoryAgePolicy, ContestEntrySafety
from .content_moderation import ContentModeration
from .email import EmailSettings, EmailEventSetting, EmailDelivery, EmailWebhookEvent
# Registered here so that anything building the schema from app.models sees it
# (it used to be imported only by its endpoint module).
from .verification import UserVerification
# Account security (EMAIL-2): one-time email credentials + durable auth rate limits
from .auth_security import AuthToken, AuthRateLimit, ExposedPasswordFingerprint
from .financial_controls import CommissionPayoutReview, ManualPaymentConfirmation  # noqa: F401
from .progression_safety import ProgressionSafetyHold
from .interaction_safety import UserBlock
from .account_retirement import AccountRetirement  # noqa: F401
# Finance & Payments configuration (dual cashout)
from .payment_config import (  # noqa: F401
    PaymentSettings, PaymentCredential, PaymentConfigAudit, PayoutWalletVerification, PaymentWebhookStat,
)
# Customer checkout gateways (SoncoPay collection settings)
from .checkout_gateway import CheckoutGatewaySettings, SoncoPayPayoutDestination, SoncoPayWebhookEvent  # noqa: F401

__all__ = [
    "AgePolicy", "UserAgeProfile", "DobChangeRecord", "AgeSafetyEvent", "ChildSafetyEnforcement",
    "Guardian", "GuardianRelationship", "GuardianConsent", "PendingRegistration", "UserPrivacyPreference",
    "ContestAgeEligibility", "CategoryAgePolicy", "ContestEntrySafety", "ContentModeration", "UserVerification", "EmailSettings", "EmailEventSetting", "EmailDelivery", "EmailWebhookEvent", "ProgressionSafetyHold", "UserBlock",
    "AuthToken", "AuthRateLimit", "ExposedPasswordFingerprint",
    "User", "Role", "Permission", "role_permissions", "UserTransaction", "Wallet",
    "KYCVerification", "KYCDocument", "KYCAuditLog",
    "Vote", "VoteSession", "MyFavorites", "ContestComment", "ContestLike", "PageView", "ContestantReaction", "ContestantShare", "ReactionType",
    "Continent", "Region", "Country", "City",
    "DSPWallet", "DSPTransaction", "DSPExchangeRate", "DigitalProduct", "DigitalPurchase", "ProductReview",
    "ContestType", "ContestCategory", "ContestSeason", "ContestStage", "Contestant", "ContestSubmission", "ContestantRanking", "ContestantSeason", "ContestSeasonLink", "TopHigh5Result",
    "FanClub", "ClubAdmin", "ClubMembership", "ClubWallet", "ClubTransaction", "TransactionApproval", "ClubContent", "ClubContentComment", "ClubContentLike",
    "AffiliateTree", "CommissionRate", "AffiliateCommission", "ReferralLink", "ReferralClick", "FoundingMember", "RevenueShare",
    "AdCampaign", "AdCreative", "AdPlacement", "AdImpression", "AdClick", "AdRevenueShare", "AdBudgetTransaction", "AdPerformanceMetrics",
    "ChartOfAccounts", "JournalEntry", "JournalLine", "FinancialReport", "RevenueTransaction", "TaxConfiguration", "AuditTrail",
    "FoundingPoolSnapshot", "FoundingPoolSnapshotLine",
    "MemberFmpLedger", "MemberFmpBalance",
    "Media", "Contest", "ContestTemplate", "Location", "ContestEntry", "ContestVote",
    "Category",
    "Prize", "PrizeWinner", "Commission",
    "Comment", "Like", "Report",
    "Follow", "Affiliation", "ReferralCode", "UserVoteRanking",
    "SearchHistory",
    "Notification", "NotificationType",
    "Invitation", "InvitationStatus",
    "PaymentMethod", "ProductType", "Deposit", "PaymentMethodCategory", "CryptoNetwork", "DepositStatus",
    "Post", "PostMedia", "PostComment", "PostReaction", "PostCommentReaction", "PostShare", "PostType", "PostVisibility", "ReactionType",
    "SocialGroup", "GroupMember", "GroupJoinRequest", "GroupMessage", "MessageReadReceipt", "GroupType", "GroupMemberRole", "MessageType", "MessageStatus",
    "Feed",
    "PrivateConversation", "ConversationParticipant", "PrivateMessage", "PrivateMessageReadReceipt", "GroupInvitation", "ConversationType", "PrivateMessageStatus",
    "ContactMessage",
    "NewsletterSubscription",
    "LoginLog",
    "UserEncryptionKeys",
    "Round",
    "ReferralShareLink", "ReferralShareClick", "ReferralShareConversion",
]
from .seller_verification import (  # noqa: F401
    SellerApplication, SellerApplicationEvent, SellerClassificationReview, SellerDocument, SellerFxRate,
    SellerJurisdictionRule, SellerProfile, SellerProviderEvent, SellerVerificationCheck,
)
from .advertising_v2 import (  # noqa: F401
    AdvAdsenseBucket, AdvAdsenseImport, AdvAdsenseMonth, AdvAllocation, AdvAnnualAdsPayment, AdvCampaign,
    AdvBooking, AdvCampaignDay, AdvCreative, AdvCreditMovement, AdvEntryOrigin, AdvGeoAttestation,
    AdvImpressionEvent, AdvLead, AdvMediaUpload,
    AdvServeDecision, AdvSettings,
)
from .missed_earning import MissedEarning  # noqa: F401
from .internal_wallet import InternalWalletPayment, InternalWalletPaymentLine  # noqa: F401
from .dsm_restoration import DsmSponsorRestoration  # noqa: F401
