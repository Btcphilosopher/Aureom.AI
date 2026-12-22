#!/usr/bin/env julia
#=
Infinite short-video feed ranking engine (educational reference implementation)
Language: Julia 1.9+
Dependencies: Julia standard library only.
Run:
    julia infinite_feed.jl
Run tests:
    julia infinite_feed.jl test
Run a demo:
    julia infinite_feed.jl demo

This is an original, local reference implementation of an infinite-scroll
recommendation system. It is not TikTok's proprietary algorithm and does not
connect to TikTok. It models the core engineering pieces:
  * candidate retrieval and eligibility filtering
  * multi-signal ranking
  * watch-time and completion prediction
  * user-interest profiles and online feedback updates
  * creator and topic diversity
  * freshness, exploration, and repetition controls
  * session-aware reranking and pagination
  * user controls, safety gates, and explainability
  * deterministic simulation fixtures and tests

The implementation deliberately makes ranking inspectable. In a real service,
the feature store, model serving, event stream, moderation systems, and
experimentation platform would be separate services.
=#

module InfiniteFeed

using Random
using Statistics
using Dates
using UUIDs
using Serialization
using Printf
using Test

export Video, UserProfile, FeedConfig, FeedEngine, FeedSession, FeedbackEvent,
       CandidatePool, RankExplanation, create_demo_engine, next_page!,
       record_feedback!, rank_candidates, explain_recommendation,
       run_demo, run_tests, save_engine, load_engine, add_video!,
       update_user_interest!, set_topic_preference!, block_creator!,
       mute_topic!, report_video!, refresh_candidates!, reset_session!

# ---------------------------------------------------------------------------
# 1. Constants and domain vocabulary
# ---------------------------------------------------------------------------

const DEFAULT_PAGE_SIZE = 12
const MAX_PAGE_SIZE = 100
const MIN_PAGE_SIZE = 1
const EMBEDDING_DIM = 16
const SCORE_EPSILON = 1.0e-9
const HOUR_SECONDS = 3_600.0
const DAY_SECONDS = 86_400.0
const WEEK_SECONDS = 7.0 * DAY_SECONDS
const MODEL_VERSION = "0.1.0-reference"

const EVENT_WATCH = :watch
const EVENT_LIKE = :like
const EVENT_DISLIKE = :dislike
const EVENT_SHARE = :share
const EVENT_COMMENT = :comment
const EVENT_FOLLOW = :follow
const EVENT_SKIP = :skip
const EVENT_REPLAY = :replay
const EVENT_SAVE = :save
const EVENT_HIDE = :hide
const EVENT_REPORT = :report

const VALID_EVENTS = Set([
    EVENT_WATCH, EVENT_LIKE, EVENT_DISLIKE, EVENT_SHARE, EVENT_COMMENT,
    EVENT_FOLLOW, EVENT_SKIP, EVENT_REPLAY, EVENT_SAVE, EVENT_HIDE,
    EVENT_REPORT
])

const DEFAULT_TOPIC_PRIORS = Dict{String,Float64}(
    "music" => 0.10,
    "comedy" => 0.10,
    "sport" => 0.10,
    "technology" => 0.10,
    "education" => 0.10,
    "food" => 0.10,
    "travel" => 0.10,
    "gaming" => 0.10,
    "fashion" => 0.10,
    "science" => 0.10
)

# ---------------------------------------------------------------------------
# 2. Utility functions
# ---------------------------------------------------------------------------

clamp01(x::Real) = clamp(Float64(x), 0.0, 1.0)

function safe_divide(a::Real, b::Real; default::Float64=0.0)
    abs(Float64(b)) <= SCORE_EPSILON && return default
    return Float64(a) / Float64(b)
end

function normalize_weights(weights::AbstractDict{K,<:Real}) where K
    isempty(weights) && return Dict{K,Float64}()
    cleaned = Dict{K,Float64}(k => max(0.0, Float64(v)) for (k, v) in weights)
    total = sum(values(cleaned))
    total <= SCORE_EPSILON && return Dict{K,Float64}(k => 1.0 / length(cleaned)
                                                     for k in keys(cleaned))
    return Dict{K,Float64}(k => v / total for (k, v) in cleaned)
end

function cosine_similarity(a::AbstractVector{<:Real},
                            b::AbstractVector{<:Real})
    length(a) == length(b) || return 0.0
    na = sqrt(sum(abs2, a))
    nb = sqrt(sum(abs2, b))
    (na <= SCORE_EPSILON || nb <= SCORE_EPSILON) && return 0.0
    return clamp(sum(Float64(a[i]) * Float64(b[i]) for i in eachindex(a)) /
                 (na * nb), -1.0, 1.0)
end

function l2_normalize(v::AbstractVector{<:Real})
    n = sqrt(sum(abs2, v))
    n <= SCORE_EPSILON && return zeros(Float64, length(v))
    return Float64.(v) ./ n
end

function stable_hash_int(s::AbstractString)
    # A deterministic lightweight hash for repeatable demo embeddings.
    h = UInt64(0xcbf29ce484222325)
    for b in codeunits(s)
        h = (h ⊻ UInt64(b)) * UInt64(0x100000001b3)
    end
    return Int(mod(h, UInt64(typemax(Int))))
end

function text_embedding(text::AbstractString; dim::Int=EMBEDDING_DIM)
    dim > 0 || throw(ArgumentError("embedding dimension must be positive"))
    out = zeros(Float64, dim)
    tokens = split(lowercase(text), r"[^a-z0-9]+")
    for token in tokens
        isempty(token) && continue
        seed = stable_hash_int(token)
        rng = MersenneTwister(seed)
        for i in 1:dim
            out[i] += randn(rng)
        end
    end
    return l2_normalize(out)
end

function age_hours(timestamp::DateTime, now::DateTime)
    return max(0.0, Dates.value(now - timestamp) / 3_600_000.0)
end

function exponential_decay(age::Real, half_life::Real)
    half_life <= 0 && return 0.0
    return exp(-log(2.0) * max(0.0, Float64(age)) / Float64(half_life))
end

function percentile(values::AbstractVector{<:Real}, p::Real)
    isempty(values) && return 0.0
    return Float64(quantile(Float64.(values), clamp01(p)))
end

function bounded_log1p(x::Real; scale::Float64=1.0)
    return log1p(max(0.0, Float64(x)) * scale)
end

function safe_string(x)
    return strip(string(x))
end

function unique_nonempty(items)
    out = String[]
    seen = Set{String}()
    for item in items
        s = lowercase(strip(string(item)))
        if !isempty(s) && !(s in seen)
            push!(out, s)
            push!(seen, s)
        end
    end
    return out
end

function dict_add!(d::Dict{String,Float64}, key::String, amount::Real)
    d[key] = get(d, key, 0.0) + Float64(amount)
    return d
end

function softmax(values::AbstractVector{<:Real}; temperature::Float64=1.0)
    isempty(values) && return Float64[]
    t = max(temperature, 1.0e-4)
    m = maximum(values)
    exps = exp.((Float64.(values) .- m) ./ t)
    total = sum(exps)
    total <= SCORE_EPSILON && return fill(1.0 / length(values), length(values))
    return exps ./ total
end

function cosine_distance(a, b)
    return 1.0 - cosine_similarity(a, b)
end

function jaccard_similarity(a, b)
    sa, sb = Set(a), Set(b)
    isempty(union(sa, sb)) && return 0.0
    return length(intersect(sa, sb)) / length(union(sa, sb))
end

function ensure_embedding(v::AbstractVector{<:Real}; dim::Int=EMBEDDING_DIM)
    if isempty(v)
        return zeros(Float64, dim)
    end
    length(v) == dim || throw(ArgumentError("embedding must have $dim dimensions"))
    return l2_normalize(v)
end

function timestamp_now()
    return Dates.now()
end

# ---------------------------------------------------------------------------
# 3. Data structures
# ---------------------------------------------------------------------------

Base.@kwdef mutable struct Video
    id::String = string(uuid4())
    creator_id::String = "creator_unknown"
    title::String = ""
    description::String = ""
    topics::Vector{String} = String[]
    hashtags::Vector{String} = String[]
    embedding::Vector{Float64} = zeros(Float64, EMBEDDING_DIM)
    duration_seconds::Float64 = 30.0
    created_at::DateTime = timestamp_now()
    views::Int = 0
    likes::Int = 0
    shares::Int = 0
    comments::Int = 0
    saves::Int = 0
    reports::Int = 0
    quality_score::Float64 = 0.5
    moderation_status::Symbol = :approved
    language::String = "en"
    region::String = "global"
    age_restricted::Bool = false
    sensitive::Bool = false
    is_ad::Bool = false
    is_duplicate::Bool = false
    metadata::Dict{String,Any} = Dict{String,Any}()
end

function Video(; id=string(uuid4()), creator_id="creator_unknown",
               title="", description="", topics=String[], hashtags=String[],
               embedding=Float64[], duration_seconds=30.0,
               created_at=timestamp_now(), views=0, likes=0, shares=0,
               comments=0, saves=0, reports=0, quality_score=0.5,
               moderation_status=:approved, language="en", region="global",
               age_restricted=false, sensitive=false, is_ad=false,
               is_duplicate=false, metadata=Dict{String,Any}())
    alltopics = unique_nonempty(vcat(topics, hashtags))
    text = string(title, " ", description, " ", join(alltopics, " "))
    emb = isempty(embedding) ? text_embedding(text) : ensure_embedding(embedding)
    return Video(string(id), string(creator_id), string(title), string(description),
                 alltopics, unique_nonempty(hashtags), emb,
                 max(1.0, Float64(duration_seconds)), created_at,
                 Int(views), Int(likes), Int(shares), Int(comments), Int(saves),
                 Int(reports), clamp01(quality_score), Symbol(moderation_status),
                 string(language), string(region), Bool(age_restricted),
                 Bool(sensitive), Bool(is_ad), Bool(is_duplicate),
                 Dict{String,Any}(metadata))
end

Base.@kwdef mutable struct UserProfile
    id::String = "user_demo"
    interests::Dict{String,Float64} = copy(DEFAULT_TOPIC_PRIORS)
    embedding::Vector{Float64} = zeros(Float64, EMBEDDING_DIM)
    creator_affinity::Dict{String,Float64} = Dict{String,Float64}()
    topic_preferences::Dict{String,Float64} = Dict{String,Float64}()
    blocked_creators::Set{String} = Set{String}()
    muted_topics::Set{String} = Set{String}()
    seen_video_ids::Set{String} = Set{String}()
    hidden_video_ids::Set{String} = Set{String}()
    reported_video_ids::Set{String} = Set{String}()
    followed_creators::Set{String} = Set{String}()
    language::String = "en"
    region::String = "global"
    age_verified::Bool = true
    safety_mode::Bool = true
    preferred_duration_min::Float64 = 0.0
    preferred_duration_max::Float64 = 180.0
    session_count::Int = 0
    total_watch_seconds::Float64 = 0.0
    last_active::DateTime = timestamp_now()
    metadata::Dict{String,Any} = Dict{String,Any}()
end

function UserProfile(id::AbstractString; interests=copy(DEFAULT_TOPIC_PRIORS),
                     language="en", region="global", age_verified=true,
                     safety_mode=true)
    return UserProfile(String(id), normalize_weights(interests),
        zeros(Float64, EMBEDDING_DIM), Dict{String,Float64}(),
        Dict{String,Float64}(), Set{String}(), Set{String}(), Set{String}(),
        Set{String}(), Set{String}(), Set{String}(), String(language),
        String(region), Bool(age_verified), Bool(safety_mode), 0.0, 180.0,
        0, 0.0, timestamp_now(), Dict{String,Any}())
end

Base.@kwdef mutable struct FeedConfig
    page_size::Int = DEFAULT_PAGE_SIZE
    candidate_limit::Int = 500
    max_per_creator_per_page::Int = 2
    max_per_topic_per_page::Int = 4
    creator_cooldown_pages::Int = 2
    freshness_half_life_hours::Float64 = 72.0
    popularity_weight::Float64 = 0.08
    interest_weight::Float64 = 0.28
    embedding_weight::Float64 = 0.20
    watch_prediction_weight::Float64 = 0.16
    quality_weight::Float64 = 0.12
    freshness_weight::Float64 = 0.08
    creator_affinity_weight::Float64 = 0.08
    exploration_weight::Float64 = 0.10
    diversity_penalty::Float64 = 0.12
    repetition_penalty::Float64 = 0.35
    ad_frequency::Int = 0
    exploration_fraction::Float64 = 0.12
    minimum_quality::Float64 = 0.15
    maximum_reports_ratio::Float64 = 0.08
    enable_ads::Bool = false
    random_seed::Int = 42
    language_fallback::Bool = true
    regional_boost::Float64 = 0.05
    debug::Bool = false
end

function validate_config!(c::FeedConfig)
    c.page_size = clamp(c.page_size, MIN_PAGE_SIZE, MAX_PAGE_SIZE)
    c.candidate_limit = max(c.page_size, c.candidate_limit)
    c.max_per_creator_per_page = max(1, c.max_per_creator_per_page)
    c.max_per_topic_per_page = max(1, c.max_per_topic_per_page)
    c.exploration_fraction = clamp01(c.exploration_fraction)
    c.minimum_quality = clamp01(c.minimum_quality)
    c.maximum_reports_ratio = clamp01(c.maximum_reports_ratio)
    return c
end

struct FeedbackEvent
    user_id::String
    video_id::String
    event_type::Symbol
    value::Float64
    watch_seconds::Float64
    completion_ratio::Float64
    timestamp::DateTime
    context::Dict{String,Any}
end

function FeedbackEvent(user_id, video_id, event_type;
                       value=1.0, watch_seconds=0.0,
                       completion_ratio=0.0, timestamp=timestamp_now(),
                       context=Dict{String,Any}())
    Symbol(event_type) in VALID_EVENTS ||
        throw(ArgumentError("unsupported feedback event: $event_type"))
    return FeedbackEvent(String(user_id), String(video_id), Symbol(event_type),
        Float64(value), max(0.0, Float64(watch_seconds)),
        clamp01(completion_ratio), timestamp, Dict{String,Any}(context))
end

struct RankExplanation
    video_id::String
    total_score::Float64
    components::Dict{String,Float64}
    notes::Vector{String}
end

mutable struct CandidatePool
    ids::Vector{String}
    generated_at::DateTime
    source_counts::Dict{String,Int}
end

CandidatePool() = CandidatePool(String[], timestamp_now(), Dict{String,Int}())

mutable struct FeedSession
    id::String
    user_id::String
    page_number::Int
    cursor::Int
    served_ids::Set{String}
    served_creators::Dict{String,Int}
    recent_topics::Vector{String}
    creator_last_page::Dict{String,Int}
    impressions::Int
    started_at::DateTime
    last_page_at::DateTime
    exhausted::Bool
    explanations::Dict{String,RankExplanation}
end

function FeedSession(user_id::AbstractString)
    now = timestamp_now()
    return FeedSession(string(uuid4()), String(user_id), 0, 1, Set{String}(),
        Dict{String,Int}(), String[], Dict{String,Int}(), 0, now, now,
        false, Dict{String,RankExplanation}())
end

mutable struct FeedEngine
    videos::Dict{String,Video}
    users::Dict{String,UserProfile}
    events::Vector{FeedbackEvent}
    config::FeedConfig
    rng::AbstractRNG
    sessions::Dict{String,FeedSession}
    candidate_cache::Dict{String,CandidatePool}
    model_metrics::Dict{String,Float64}
    lock::ReentrantLock
end

function FeedEngine(videos=Video[], users=UserProfile[];
                    config=FeedConfig())
    cfg = validate_config!(config)
    vmap = Dict(v.id => v for v in videos)
    umap = Dict(u.id => u for u in users)
    return FeedEngine(vmap, umap, FeedbackEvent[], cfg,
        MersenneTwister(cfg.random_seed), Dict{String,FeedSession}(),
        Dict{String,CandidatePool}(), Dict{String,Float64}(), ReentrantLock())
end

# ---------------------------------------------------------------------------
# 4. Catalog and user management
# ---------------------------------------------------------------------------

function add_video!(engine::FeedEngine, video::Video)
    lock(engine.lock) do
        engine.videos[video.id] = video
        empty!(engine.candidate_cache)
    end
    return video
end

function add_user!(engine::FeedEngine, user::UserProfile)
    lock(engine.lock) do
        engine.users[user.id] = user
    end
    return user
end

function get_user(engine::FeedEngine, user_id::String)
    haskey(engine.users, user_id) || throw(KeyError("unknown user $user_id"))
    return engine.users[user_id]
end

function get_video(engine::FeedEngine, video_id::String)
    haskey(engine.videos, video_id) || throw(KeyError("unknown video $video_id"))
    return engine.videos[video_id]
end

function update_user_interest!(engine::FeedEngine, user_id::String,
                               topic::String, amount::Real)
    user = get_user(engine, user_id)
    key = lowercase(strip(topic))
    isempty(key) && return user
    dict_add!(user.interests, key, Float64(amount))
    user.interests[key] = clamp(user.interests[key], -2.0, 2.0)
    return user
end

function set_topic_preference!(engine::FeedEngine, user_id::String,
                               topic::String, value::Real)
    user = get_user(engine, user_id)
    user.topic_preferences[lowercase(strip(topic))] = clamp(Float64(value), -1.0, 1.0)
    return user
end

function block_creator!(engine::FeedEngine, user_id::String, creator_id::String)
    push!(get_user(engine, user_id).blocked_creators, creator_id)
    return nothing
end

function mute_topic!(engine::FeedEngine, user_id::String, topic::String)
    push!(get_user(engine, user_id).muted_topics, lowercase(strip(topic)))
    return nothing
end

function report_video!(engine::FeedEngine, user_id::String, video_id::String)
    user = get_user(engine, user_id)
    video = get_video(engine, video_id)
    push!(user.reported_video_ids, video_id)
    video.reports += 1
    return nothing
end

function follow_creator!(engine::FeedEngine, user_id::String, creator_id::String)
    user = get_user(engine, user_id)
    push!(user.followed_creators, creator_id)
    user.creator_affinity[creator_id] = max(1.0,
        get(user.creator_affinity, creator_id, 0.0))
    return nothing
end

function reset_user_history!(engine::FeedEngine, user_id::String)
    user = get_user(engine, user_id)
    empty!(user.seen_video_ids)
    empty!(user.hidden_video_ids)
    empty!(user.reported_video_ids)
    return user
end

# ---------------------------------------------------------------------------
# 5. Eligibility, moderation and policy filters
# ---------------------------------------------------------------------------

function is_approved(video::Video)
    return video.moderation_status == :approved
end

function is_quality_eligible(video::Video, config::FeedConfig)
    return video.quality_score >= config.minimum_quality
end

function is_not_overreported(video::Video, config::FeedConfig)
    ratio = safe_divide(video.reports, max(video.views, 1))
    return ratio <= config.maximum_reports_ratio
end

function language_eligible(video::Video, user::UserProfile,
                           config::FeedConfig)
    video.language == user.language && return true
    return config.language_fallback && video.language == "en"
end

function region_eligible(video::Video, user::UserProfile)
    return video.region == "global" || user.region == "global" ||
           video.region == user.region
end

function duration_eligible(video::Video, user::UserProfile)
    return user.preferred_duration_min <= video.duration_seconds <=
           user.preferred_duration_max
end

function safety_eligible(video::Video, user::UserProfile)
    if video.age_restricted && !user.age_verified
        return false
    end
    if user.safety_mode && video.sensitive
        return false
    end
    return true
end

function user_control_eligible(video::Video, user::UserProfile)
    video.creator_id in user.blocked_creators && return false
    video.id in user.hidden_video_ids && return false
    video.id in user.reported_video_ids && return false
    any(t -> t in user.muted_topics, video.topics) && return false
    return true
end

function ad_eligible(video::Video, config::FeedConfig)
    return !video.is_ad || config.enable_ads
end

function is_eligible(video::Video, user::UserProfile, config::FeedConfig;
                     allow_seen::Bool=false)
    is_approved(video) || return false
    is_quality_eligible(video, config) || return false
    is_not_overreported(video, config) || return false
    language_eligible(video, user, config) || return false
    region_eligible(video, user) || return false
    duration_eligible(video, user) || return false
    safety_eligible(video, user) || return false
    user_control_eligible(video, user) || return false
    ad_eligible(video, config) || return false
    (!allow_seen && video.id in user.seen_video_ids) && return false
    video.is_duplicate && return false
    return true
end

function eligibility_reason(video::Video, user::UserProfile,
                            config::FeedConfig)
    is_approved(video) || return "not approved"
    is_quality_eligible(video, config) || return "quality below threshold"
    is_not_overreported(video, config) || return "report ratio too high"
    language_eligible(video, user, config) || return "language mismatch"
    region_eligible(video, user) || return "region mismatch"
    duration_eligible(video, user) || return "duration preference mismatch"
    safety_eligible(video, user) || return "safety restriction"
    user_control_eligible(video, user) || return "blocked, hidden, reported, or muted"
    ad_eligible(video, config) || return "advertising disabled"
    video.is_duplicate && return "duplicate content"
    return "eligible"
end

# ---------------------------------------------------------------------------
# 6. Candidate retrieval
# ---------------------------------------------------------------------------

function topic_overlap_score(video::Video, user::UserProfile)
    isempty(video.topics) && return 0.0
    vals = [get(user.interests, t, 0.0) for t in video.topics]
    return clamp01((mean(vals) + 1.0) / 2.0)
end

function followed_creator_score(video::Video, user::UserProfile)
    video.creator_id in user.followed_creators && return 1.0
    return clamp01(get(user.creator_affinity, video.creator_id, 0.0))
end

function retrieval_score(video::Video, user::UserProfile, now::DateTime)
    interest = topic_overlap_score(video, user)
    embed = (cosine_similarity(video.embedding, user.embedding) + 1.0) / 2.0
    freshness = exponential_decay(age_hours(video.created_at, now), 168.0)
    creator = followed_creator_score(video, user)
    popularity = bounded_log1p(video.views) / 20.0
    return 0.40 * interest + 0.25 * clamp01(embed) +
           0.15 * freshness + 0.10 * creator + 0.10 * clamp01(popularity)
end

function retrieve_candidates(engine::FeedEngine, user::UserProfile;
                             now::DateTime=timestamp_now(),
                             limit::Int=engine.config.candidate_limit)
    candidates = Video[]
    for video in values(engine.videos)
        is_eligible(video, user, engine.config) || continue
        push!(candidates, video)
    end
    sort!(candidates, by=v -> retrieval_score(v, user, now), rev=true)
    return candidates[1:min(limit, length(candidates))]
end

function refresh_candidates!(engine::FeedEngine, user_id::String)
    user = get_user(engine, user_id)
    candidates = retrieve_candidates(engine, user)
    pool = CandidatePool([v.id for v in candidates], timestamp_now(),
                         Dict("catalog" => length(candidates)))
    engine.candidate_cache[user_id] = pool
    return pool
end

function cached_candidates(engine::FeedEngine, user::UserProfile)
    pool = get(engine.candidate_cache, user.id, nothing)
    if pool === nothing || age_hours(pool.generated_at, timestamp_now()) > 0.25
        pool = refresh_candidates!(engine, user.id)
    end
    return [engine.videos[id] for id in pool.ids if haskey(engine.videos, id)]
end

# ---------------------------------------------------------------------------
# 7. Prediction features
# ---------------------------------------------------------------------------

function popularity_feature(video::Video)
    raw = log1p(max(0, video.views))
    return clamp01(raw / 15.0)
end

function engagement_rate(video::Video)
    interactions = video.likes + 2 * video.shares + video.comments + video.saves
    return clamp01(safe_divide(interactions, max(video.views, 1)) * 5.0)
end

function quality_feature(video::Video)
    report_penalty = clamp01(safe_divide(video.reports, max(video.views, 1)) * 20)
    return clamp01(video.quality_score * (1.0 - report_penalty))
end

function freshness_feature(video::Video, config::FeedConfig, now::DateTime)
    age = age_hours(video.created_at, now)
    return exponential_decay(age, config.freshness_half_life_hours)
end

function interest_feature(video::Video, user::UserProfile)
    return topic_overlap_score(video, user)
end

function embedding_feature(video::Video, user::UserProfile)
    return clamp01((cosine_similarity(video.embedding, user.embedding) + 1.0) / 2.0)
end

function creator_affinity_feature(video::Video, user::UserProfile)
    return followed_creator_score(video, user)
end

function duration_fit_feature(video::Video, user::UserProfile)
    midpoint = (user.preferred_duration_min + user.preferred_duration_max) / 2
    width = max(1.0, user.preferred_duration_max - user.preferred_duration_min)
    return clamp01(1.0 - abs(video.duration_seconds - midpoint) / width)
end

function social_proof_feature(video::Video)
    likes = safe_divide(video.likes, max(video.views, 1))
    shares = safe_divide(video.shares, max(video.views, 1))
    comments = safe_divide(video.comments, max(video.views, 1))
    return clamp01(0.35 * likes * 5 + 0.40 * shares * 10 + 0.25 * comments * 5)
end

function predicted_completion(video::Video, user::UserProfile)
    duration = max(1.0, video.duration_seconds)
    base = 0.82 - 0.0025 * duration
    interest = interest_feature(video, user)
    affinity = creator_affinity_feature(video, user)
    embedding = embedding_feature(video, user)
    return clamp01(base + 0.20 * interest + 0.08 * affinity +
                   0.10 * (embedding - 0.5))
end

function predicted_watch_seconds(video::Video, user::UserProfile)
    return video.duration_seconds * predicted_completion(video, user)
end

function predicted_positive_action(video::Video, user::UserProfile)
    score = 0.04 + 0.22 * interest_feature(video, user) +
            0.10 * creator_affinity_feature(video, user) +
            0.08 * engagement_rate(video)
    return clamp01(score)
end

function exploration_feature(video::Video, user::UserProfile, rng)
    unknown_topics = count(t -> !haskey(user.interests, t), video.topics)
    novelty = safe_divide(unknown_topics, max(1, length(video.topics)))
    random_component = rand(rng)
    return clamp01(0.55 * novelty + 0.45 * random_component)
end

# ---------------------------------------------------------------------------
# 8. Ranking and scoring
# ---------------------------------------------------------------------------

function weighted_base_score(video::Video, user::UserProfile,
                             config::FeedConfig, rng;
                             now::DateTime=timestamp_now())
    components = Dict{String,Float64}()
    components["interest"] = interest_feature(video, user)
    components["embedding"] = embedding_feature(video, user)
    components["watch_prediction"] = predicted_completion(video, user)
    components["quality"] = quality_feature(video)
    components["freshness"] = freshness_feature(video, config, now)
    components["popularity"] = popularity_feature(video)
    components["creator_affinity"] = creator_affinity_feature(video, user)
    components["exploration"] = exploration_feature(video, user, rng)
    components["engagement"] = engagement_rate(video)
    components["duration_fit"] = duration_fit_feature(video, user)
    components["social_proof"] = social_proof_feature(video)

    score =
        config.interest_weight * components["interest"] +
        config.embedding_weight * components["embedding"] +
        config.watch_prediction_weight * components["watch_prediction"] +
        config.quality_weight * components["quality"] +
        config.freshness_weight * components["freshness"] +
        config.popularity_weight * components["popularity"] +
        config.creator_affinity_weight * components["creator_affinity"] +
        config.exploration_weight * components["exploration"]

    score += 0.04 * components["engagement"]
    score += 0.03 * components["duration_fit"]
    score += 0.03 * components["social_proof"]
    return clamp01(score), components
end

function rank_candidates(engine::FeedEngine, user_id::String,
                         candidates::Vector{Video};
                         now::DateTime=timestamp_now())
    user = get_user(engine, user_id)
    ranked = Tuple{Video,Float64,Dict{String,Float64}}[]
    for video in candidates
        is_eligible(video, user, engine.config) || continue
        score, components = weighted_base_score(video, user, engine.config,
                                                  engine.rng; now=now)
        push!(ranked, (video, score, components))
    end
    sort!(ranked, by=x -> x[2], rev=true)
    return ranked
end

function repetition_penalty(video::Video, session::FeedSession,
                            config::FeedConfig)
    previous = get(session.served_creators, video.creator_id, 0)
    recent = get(session.creator_last_page, video.creator_id, -100)
    cooldown = session.page_number - recent <= config.creator_cooldown_pages
    return min(0.80, previous * config.repetition_penalty * 0.25 +
               (cooldown ? config.repetition_penalty * 0.5 : 0.0))
end

function topic_saturation_penalty(video::Video, session::FeedSession,
                                  config::FeedConfig)
    isempty(video.topics) && return 0.0
    recent_count = sum(count(==(t), session.recent_topics) for t in video.topics)
    return min(0.60, recent_count * config.diversity_penalty * 0.15)
end

function diversity_penalty(video::Video, selected::Vector{Video},
                           config::FeedConfig)
    isempty(selected) && return 0.0
    creator_count = count(v -> v.creator_id == video.creator_id, selected)
    topic_count = sum(length(intersect(v.topics, video.topics)) for v in selected)
    return min(0.70, creator_count * config.diversity_penalty * 0.5 +
               topic_count * config.diversity_penalty * 0.04)
end

function rerank_score(video::Video, base::Float64, session::FeedSession,
                      selected::Vector{Video}, config::FeedConfig)
    creator_penalty = repetition_penalty(video, session, config)
    topic_penalty = topic_saturation_penalty(video, session, config)
    selected_penalty = diversity_penalty(video, selected, config)
    return max(0.0, base - creator_penalty - topic_penalty - selected_penalty)
end

function violates_page_caps(video::Video, selected::Vector{Video},
                             config::FeedConfig)
    count(v -> v.creator_id == video.creator_id, selected) >=
        config.max_per_creator_per_page && return true
    for topic in video.topics
        count(v -> topic in v.topics, selected) >= config.max_per_topic_per_page &&
            return true
    end
    return false
end

function choose_next_candidate(ranked, selected, session, config)
    best_index = 0
    best_score = -Inf
    for i in eachindex(ranked)
        video, base, _ = ranked[i]
        video.id in session.served_ids && continue
        any(v -> v.id == video.id, selected) && continue
        violates_page_caps(video, selected, config) && continue
        score = rerank_score(video, base, session, selected, config)
        if score > best_score
            best_score = score
            best_index = i
        end
    end
    return best_index, best_score
end

function build_explanation(video, base, components, final_score, notes)
    data = copy(components)
    data["base_score"] = base
    data["final_score"] = final_score
    return RankExplanation(video.id, final_score, data, copy(notes))
end

function select_diverse_page(engine::FeedEngine, user::UserProfile,
                             session::FeedSession, ranked;
                             page_size::Int=engine.config.page_size)
    selected = Video[]
    explanations = Dict{String,RankExplanation}()
    working = [(x[1], x[2], x[3]) for x in ranked]
    while length(selected) < page_size
        idx, score = choose_next_candidate(working, selected, session, engine.config)
        idx == 0 && break
        video, base, components = working[idx]
        push!(selected, video)
        notes = String[]
        components["interest"] > 0.65 && push!(notes, "matches inferred interests")
        components["freshness"] > 0.70 && push!(notes, "recently published")
        components["exploration"] > 0.65 && push!(notes, "adds discovery")
        score < base && push!(notes, "adjusted for feed diversity")
        explanations[video.id] = build_explanation(video, base, components,
                                                    score, notes)
    end
    return selected, explanations
end

# ---------------------------------------------------------------------------
# 9. Infinite-scroll session and pagination
# ---------------------------------------------------------------------------

function create_session!(engine::FeedEngine, user_id::String)
    get_user(engine, user_id)
    session = FeedSession(user_id)
    engine.sessions[session.id] = session
    user = get_user(engine, user_id)
    user.session_count += 1
    return session
end

function reset_session!(engine::FeedEngine, session_id::String)
    old = engine.sessions[session_id]
    fresh = FeedSession(old.user_id)
    engine.sessions[fresh.id] = fresh
    return fresh
end

function get_session(engine::FeedEngine, session_id::String)
    haskey(engine.sessions, session_id) ||
        throw(KeyError("unknown session $session_id"))
    return engine.sessions[session_id]
end

function update_session_after_page!(session::FeedSession, videos::Vector{Video},
                                    explanations)
    session.page_number += 1
    session.last_page_at = timestamp_now()
    for video in videos
        push!(session.served_ids, video.id)
        session.served_creators[video.creator_id] =
            get(session.served_creators, video.creator_id, 0) + 1
        session.creator_last_page[video.creator_id] = session.page_number
        append!(session.recent_topics, video.topics)
        length(session.recent_topics) > 40 &&
            deleteat!(session.recent_topics, 1:length(session.recent_topics)-40)
        session.explanations[video.id] = explanations[video.id]
        session.impressions += 1
    end
end

function next_page!(engine::FeedEngine, session_id::String;
                    page_size::Int=engine.config.page_size)
    session = get_session(engine, session_id)
    user = get_user(engine, session.user_id)
    n = clamp(page_size, MIN_PAGE_SIZE, MAX_PAGE_SIZE)

    # Candidate retrieval is refreshed when the catalog cache is stale.
    candidates = cached_candidates(engine, user)
    # Remove videos already delivered in this session, even if the user has
    # not yet generated a watch event for them.
    filter!(v -> !(v.id in session.served_ids), candidates)

    if isempty(candidates)
        session.exhausted = true
        return Video[]
    end

    ranked = rank_candidates(engine, user.id, candidates)
    selected, explanations = select_diverse_page(engine, user, session, ranked;
                                                   page_size=n)
    if isempty(selected)
        session.exhausted = true
        return Video[]
    end

    update_session_after_page!(session, selected, explanations)
    for video in selected
        push!(user.seen_video_ids, video.id)
    end
    session.exhausted = length(selected) < n
    return selected
end

function explain_recommendation(engine::FeedEngine, session_id::String,
                                video_id::String)
    session = get_session(engine, session_id)
    return get(session.explanations, video_id, nothing)
end

# ---------------------------------------------------------------------------
# 10. Feedback processing and online profile learning
# ---------------------------------------------------------------------------

function event_interest_delta(event::FeedbackEvent)
    event.event_type == EVENT_LIKE && return 0.18
    event.event_type == EVENT_SHARE && return 0.35
    event.event_type == EVENT_COMMENT && return 0.16
    event.event_type == EVENT_FOLLOW && return 0.50
    event.event_type == EVENT_SAVE && return 0.28
    event.event_type == EVENT_REPLAY && return 0.22
    event.event_type == EVENT_DISLIKE && return -0.35
    event.event_type == EVENT_SKIP && return -0.10
    event.event_type == EVENT_HIDE && return -0.70
    event.event_type == EVENT_REPORT && return -1.0
    return 0.0
end

function watch_interest_delta(event::FeedbackEvent)
    # A long watch is a positive, but weaker than an explicit like/share.
    ratio = clamp01(event.completion_ratio)
    return 0.12 * ratio - 0.04 * (1.0 - ratio)
end

function update_embedding!(user::UserProfile, video::Video, weight::Real)
    w = clamp(Float64(weight), -1.0, 1.0)
    user.embedding .= l2_normalize(user.embedding .+ w .* video.embedding)
    return user.embedding
end

function update_creator_affinity!(user::UserProfile, creator_id::String,
                                  delta::Real)
    old = get(user.creator_affinity, creator_id, 0.0)
    user.creator_affinity[creator_id] = clamp(old + Float64(delta), -1.0, 2.0)
    return user.creator_affinity[creator_id]
end

function update_topic_interests!(user::UserProfile, video::Video, delta::Real)
    for topic in video.topics
        old = get(user.interests, topic, 0.0)
        user.interests[topic] = clamp(old + Float64(delta), -2.0, 2.0)
    end
    return user.interests
end

function update_video_counters!(video::Video, event::FeedbackEvent)
    if event.event_type == EVENT_LIKE
        video.likes += 1
    elseif event.event_type == EVENT_SHARE
        video.shares += 1
    elseif event.event_type == EVENT_COMMENT
        video.comments += 1
    elseif event.event_type == EVENT_SAVE
        video.saves += 1
    elseif event.event_type == EVENT_REPORT
        video.reports += 1
    end
    return video
end

function record_feedback!(engine::FeedEngine, event::FeedbackEvent)
    lock(engine.lock) do
        user = get_user(engine, event.user_id)
        video = get_video(engine, event.video_id)
        push!(engine.events, event)
        user.last_active = event.timestamp
        user.total_watch_seconds += event.watch_seconds
        delta = event.event_type == EVENT_WATCH ?
            watch_interest_delta(event) : event_interest_delta(event)
        update_topic_interests!(user, video, delta)
        update_embedding!(user, video, delta * 0.20)
        update_creator_affinity!(user, video.creator_id, delta * 0.35)
        update_video_counters!(video, event)

        if event.event_type == EVENT_HIDE
            push!(user.hidden_video_ids, video.id)
        elseif event.event_type == EVENT_REPORT
            push!(user.reported_video_ids, video.id)
        elseif event.event_type == EVENT_FOLLOW
            push!(user.followed_creators, video.creator_id)
        end
        empty!(engine.candidate_cache)
    end
    return event
end

function record_watch!(engine::FeedEngine, user_id::String, video_id::String,
                       watch_seconds::Real)
    video = get_video(engine, video_id)
    ratio = clamp01(Float64(watch_seconds) / video.duration_seconds)
    video.views += 1
    event = FeedbackEvent(user_id, video_id, EVENT_WATCH;
                          watch_seconds=watch_seconds, completion_ratio=ratio)
    return record_feedback!(engine, event)
end

function record_action!(engine::FeedEngine, user_id::String, video_id::String,
                        action::Symbol)
    return record_feedback!(engine, FeedbackEvent(user_id, video_id, action))
end

# ---------------------------------------------------------------------------
# 11. Model calibration and operational metrics
# ---------------------------------------------------------------------------

function event_count(engine::FeedEngine, kind::Symbol)
    return count(e -> e.event_type == kind, engine.events)
end

function aggregate_watch_seconds(engine::FeedEngine)
    return sum(e.watch_seconds for e in engine.events)
end

function average_completion(engine::FeedEngine)
    watches = filter(e -> e.event_type == EVENT_WATCH, engine.events)
    isempty(watches) && return 0.0
    return mean(e.completion_ratio for e in watches)
end

function interaction_rate(engine::FeedEngine)
    isempty(engine.events) && return 0.0
    positive = count(e -> e.event_type in
        (EVENT_LIKE, EVENT_SHARE, EVENT_COMMENT, EVENT_SAVE), engine.events)
    return positive / length(engine.events)
end

function report_rate(engine::FeedEngine)
    isempty(engine.events) && return 0.0
    return event_count(engine, EVENT_REPORT) / length(engine.events)
end

function creator_coverage(videos::Vector{Video})
    isempty(videos) && return 0.0
    return length(unique(v.creator_id for v in videos)) / length(videos)
end

function topic_coverage(videos::Vector{Video})
    isempty(videos) && return 0.0
    topics = unique(t for v in videos for t in v.topics)
    return length(topics) / length(videos)
end

function catalog_health(engine::FeedEngine)
    videos = collect(values(engine.videos))
    isempty(videos) && return Dict("videos" => 0.0, "approved_ratio" => 0.0)
    approved = count(is_approved, videos)
    return Dict(
        "videos" => Float64(length(videos)),
        "approved_ratio" => approved / length(videos),
        "mean_quality" => mean(v.quality_score for v in videos),
        "creator_count" => Float64(length(unique(v.creator_id for v in videos))),
        "topic_count" => Float64(length(unique(t for v in videos for t in v.topics)))
    )
end

function compute_metrics(engine::FeedEngine)
    metrics = Dict{String,Float64}()
    metrics["events"] = Float64(length(engine.events))
    metrics["watch_seconds"] = aggregate_watch_seconds(engine)
    metrics["average_completion"] = average_completion(engine)
    metrics["interaction_rate"] = interaction_rate(engine)
    metrics["report_rate"] = report_rate(engine)
    metrics["likes"] = Float64(event_count(engine, EVENT_LIKE))
    metrics["shares"] = Float64(event_count(engine, EVENT_SHARE))
    metrics["hides"] = Float64(event_count(engine, EVENT_HIDE))
    metrics["reports"] = Float64(event_count(engine, EVENT_REPORT))
    merge!(metrics, catalog_health(engine))
    engine.model_metrics = metrics
    return metrics
end

function print_metrics(engine::FeedEngine)
    metrics = compute_metrics(engine)
    println("Feed metrics")
    for key in sort(collect(keys(metrics)))
        @printf("  %-22s %10.4f\n", key, metrics[key])
    end
    return metrics
end

# ---------------------------------------------------------------------------
# 12. Lightweight exploration policy
# ---------------------------------------------------------------------------

function exploration_quota(page_size::Int, config::FeedConfig)
    return clamp(round(Int, page_size * config.exploration_fraction), 0, page_size)
end

function exploration_candidates(ranked, quota::Int)
    isempty(ranked) && return Tuple{Video,Float64,Dict{String,Float64}}[]
    sorted = sort(copy(ranked), by=x -> x[3]["exploration"], rev=true)
    return sorted[1:min(quota, length(sorted))]
end

function is_exploration_candidate(video::Video, user::UserProfile)
    return any(t -> !haskey(user.interests, t), video.topics)
end

function novelty_score(video::Video, user::UserProfile)
    isempty(video.topics) && return 0.0
    return count(t -> !haskey(user.interests, t), video.topics) /
           length(video.topics)
end

function discovery_boost(video::Video, user::UserProfile, config::FeedConfig)
    return config.exploration_weight * novelty_score(video, user)
end

# ---------------------------------------------------------------------------
# 13. Creator fairness and exposure controls
# ---------------------------------------------------------------------------

function creator_exposure(engine::FeedEngine)
    exposure = Dict{String,Int}()
    for session in values(engine.sessions)
        for (creator, count_value) in session.served_creators
            exposure[creator] = get(exposure, creator, 0) + count_value
        end
    end
    return exposure
end

function creator_exposure_share(engine::FeedEngine)
    exposure = creator_exposure(engine)
    total = sum(values(exposure))
    total == 0 && return Dict{String,Float64}()
    return Dict(k => v / total for (k, v) in exposure)
end

function gini_coefficient(values_in::AbstractVector{<:Real})
    isempty(values_in) && return 0.0
    x = sort(max.(0.0, Float64.(values_in)))
    sumx = sum(x)
    sumx <= SCORE_EPSILON && return 0.0
    n = length(x)
    weighted = sum(i * x[i] for i in 1:n)
    return (2 * weighted) / (n * sumx) - (n + 1) / n
end

function creator_exposure_gini(engine::FeedEngine)
    shares = collect(values(creator_exposure_share(engine)))
    return gini_coefficient(shares)
end

function creator_fairness_adjustment(video::Video, exposure, strength::Float64)
    current = get(exposure, video.creator_id, 0)
    return strength / sqrt(1.0 + current)
end

# ---------------------------------------------------------------------------
# 14. Feed controls and user transparency
# ---------------------------------------------------------------------------

function why_this_video(explanation::RankExplanation)
    ordered = sort(collect(explanation.components),
                   by=x -> x[2], rev=true)
    strongest = [first(x) for x in ordered[1:min(3, length(ordered))]]
    return isempty(explanation.notes) ?
        "Ranked using: " * join(strongest, ", ") :
        join(explanation.notes, "; ")
end

function user_interest_summary(user::UserProfile; limit::Int=8)
    pairs_sorted = sort(collect(user.interests), by=last, rev=true)
    return pairs_sorted[1:min(limit, length(pairs_sorted))]
end

function clear_muted_topic!(engine::FeedEngine, user_id::String, topic::String)
    delete!(get_user(engine, user_id).muted_topics, lowercase(strip(topic)))
    return nothing
end

function unblock_creator!(engine::FeedEngine, user_id::String, creator_id::String)
    delete!(get_user(engine, user_id).blocked_creators, creator_id)
    return nothing
end

function unhide_video!(engine::FeedEngine, user_id::String, video_id::String)
    delete!(get_user(engine, user_id).hidden_video_ids, video_id)
    return nothing
end

function reset_topic_interests!(engine::FeedEngine, user_id::String)
    user = get_user(engine, user_id)
    empty!(user.interests)
    merge!(user.interests, DEFAULT_TOPIC_PRIORS)
    user.embedding .= 0.0
    return user
end

# ---------------------------------------------------------------------------
# 15. Persistence (local prototype only)
# ---------------------------------------------------------------------------

function save_engine(engine::FeedEngine, path::AbstractString)
    open(path, "w") do io
        serialize(io, engine)
    end
    return path
end

function load_engine(path::AbstractString)
    open(path, "r") do io
        obj = deserialize(io)
        obj isa FeedEngine || throw(ArgumentError("file is not a FeedEngine"))
        return obj
    end
end

# Serialization is convenient for a local prototype. A production system
# should use a versioned database schema and explicit migrations.

# ---------------------------------------------------------------------------
# 16. Synthetic data generation
# ---------------------------------------------------------------------------

const DEMO_CREATORS = [
    "northstar_studio", "pixel_kitchen", "the_daily_lab", "fieldnotes_media",
    "orbit_music", "goal_line", "curious_minds", "wander_frames",
    "craft_corner", "comedy_foundry", "green_future", "arcade_house"
]

const DEMO_TOPICS = [
    "music", "comedy", "sport", "technology", "education", "food",
    "travel", "gaming", "fashion", "science", "design", "history"
]

const DEMO_TITLES = [
    "A tiny experiment with a surprising result",
    "Three ideas worth thinking about today",
    "A quick guide for curious people",
    "Behind the scenes of a creative project",
    "The moment everything finally clicked",
    "A practical trick you can try at home",
    "An unexpected view from the road",
    "Why this small detail matters",
    "A new way to look at an old subject",
    "A short performance from the studio",
    "The question everyone keeps asking",
    "A satisfying process from start to finish"
]

function make_demo_video(i::Int, rng::AbstractRNG)
    topic = DEMO_TOPICS[mod1(i, length(DEMO_TOPICS))]
    second = DEMO_TOPICS[mod1(i + 5, length(DEMO_TOPICS))]
    creator = DEMO_CREATORS[mod1(i, length(DEMO_CREATORS))]
    title = DEMO_TITLES[mod1(i, length(DEMO_TITLES))]
    age_hours_value = rand(rng) * 24 * 14
    created = timestamp_now() - Millisecond(round(Int, age_hours_value * 3_600_000))
    views = rand(rng, 100:250_000)
    likes = round(Int, views * rand(rng, 0.01:0.01:0.12))
    shares = round(Int, views * rand(rng, 0.001:0.001:0.03))
    comments = round(Int, views * rand(rng, 0.001:0.001:0.02))
    return Video(
        id="video_$(lpad(i, 4, '0'))",
        creator_id=creator,
        title=title * " #$(i)",
        description="A short-form video about $topic and $second.",
        topics=[topic, second],
        hashtags=["#$topic", "#$second"],
        duration_seconds=rand(rng, 8.0:1.0:90.0),
        created_at=created,
        views=views,
        likes=likes,
        shares=shares,
        comments=comments,
        saves=round(Int, views * rand(rng, 0.001:0.001:0.02)),
        quality_score=rand(rng) * 0.55 + 0.40,
        language="en",
        region="global"
    )
end

function create_demo_engine(; video_count::Int=240, seed::Int=42)
    rng = MersenneTwister(seed)
    videos = [make_demo_video(i, rng) for i in 1:video_count]
    user = UserProfile("demo_user"; interests=copy(DEFAULT_TOPIC_PRIORS))
    user.interests["technology"] = 0.9
    user.interests["music"] = 0.8
    user.interests["design"] = 0.65
    user.interests["science"] = 0.55
    user.embedding .= l2_normalize(text_embedding("technology music design science"))
    config = FeedConfig(random_seed=seed, page_size=10)
    return FeedEngine(videos, [user]; config=config)
end

# ---------------------------------------------------------------------------
# 17. Demo runner
# ---------------------------------------------------------------------------

function run_demo(; pages::Int=3)
    engine = create_demo_engine()
    session = create_session!(engine, "demo_user")
    println("Infinite short-video feed demo")
    println("Model version: ", MODEL_VERSION)
    println("Catalog size: ", length(engine.videos))
    for page in 1:pages
        println("\nPAGE $page")
        videos = next_page!(engine, session.id; page_size=10)
        isempty(videos) && (println("No more eligible videos."); break)
        for (position, video) in enumerate(videos)
            exp = explain_recommendation(engine, session.id, video.id)
            @printf("%2d. %-12s | %-18s | %5.1fs | score %.3f\n",
                position, video.id, video.creator_id, video.duration_seconds,
                exp.total_score)
            println("    ", video.title)
            println("    ", why_this_video(exp))
        end
        # Simulate a handful of watch and like events to demonstrate learning.
        for video in videos[1:min(3, length(videos))]
            record_watch!(engine, "demo_user", video.id,
                          video.duration_seconds * 0.75)
            rand() < 0.45 && record_action!(engine, "demo_user", video.id, EVENT_LIKE)
        end
    end
    println()
    print_metrics(engine)
    return engine
end

# ---------------------------------------------------------------------------
# 18. Unit and behavioural tests
# ---------------------------------------------------------------------------

function test_utilities()
    @test safe_divide(2, 0) == 0.0
    @test clamp01(-1) == 0.0
    @test clamp01(2) == 1.0
    @test isapprox(sum(values(normalize_weights(Dict("a"=>2, "b"=>2)))), 1.0)
    @test cosine_similarity([1.0, 0.0], [1.0, 0.0]) ≈ 1.0
    @test cosine_similarity([1.0, 0.0], [0.0, 1.0]) ≈ 0.0
    @test exponential_decay(0, 24) == 1.0
    @test exponential_decay(24, 24) ≈ 0.5
    @test length(text_embedding("hello world")) == EMBEDDING_DIM
end

function test_catalog_and_eligibility()
    engine = create_demo_engine(video_count=20)
    user = get_user(engine, "demo_user")
    v = first(values(engine.videos))
    @test is_eligible(v, user, engine.config)
    blocked = Video(id="blocked", creator_id="bad", title="blocked",
                    topics=["music"], moderation_status=:removed)
    @test !is_eligible(blocked, user, engine.config)
    add_video!(engine, blocked)
    block_creator!(engine, user.id, "bad")
    @test !is_eligible(blocked, user, engine.config)
end

function test_ranking_and_pagination()
    engine = create_demo_engine(video_count=80)
    session = create_session!(engine, "demo_user")
    page1 = next_page!(engine, session.id; page_size=8)
    @test length(page1) == 8
    @test length(unique(v.id for v in page1)) == 8
    page2 = next_page!(engine, session.id; page_size=8)
    @test isempty(intersect(Set(v.id for v in page1), Set(v.id for v in page2)))
    @test length(page2) == 8
    @test explain_recommendation(engine, session.id, page1[1].id) isa RankExplanation
end

function test_feedback_learning()
    engine = create_demo_engine(video_count=20)
    user = get_user(engine, "demo_user")
    video = first(values(engine.videos))
    before = get(user.interests, first(video.topics), 0.0)
    record_action!(engine, user.id, video.id, EVENT_LIKE)
    after = get(user.interests, first(video.topics), 0.0)
    @test after > before
    @test video.likes >= 1
    record_action!(engine, user.id, video.id, EVENT_HIDE)
    @test video.id in user.hidden_video_ids
    @test !is_eligible(video, user, engine.config; allow_seen=true)
end

function test_controls()
    engine = create_demo_engine(video_count=15)
    user = get_user(engine, "demo_user")
    video = first(values(engine.videos))
    block_creator!(engine, user.id, video.creator_id)
    @test !is_eligible(video, user, engine.config; allow_seen=true)
    unblock_creator!(engine, user.id, video.creator_id)
    @test is_eligible(video, user, engine.config; allow_seen=true)
    mute_topic!(engine, user.id, first(video.topics))
    @test !is_eligible(video, user, engine.config; allow_seen=true)
    clear_muted_topic!(engine, user.id, first(video.topics))
end

function test_metrics()
    engine = create_demo_engine(video_count=30)
    session = create_session!(engine, "demo_user")
    videos = next_page!(engine, session.id; page_size=5)
    for v in videos
        record_watch!(engine, "demo_user", v.id, v.duration_seconds / 2)
    end
    metrics = compute_metrics(engine)
    @test metrics["events"] == 5.0
    @test metrics["average_completion"] > 0.0
    @test metrics["watch_seconds"] > 0.0
end

function test_persistence()
    engine = create_demo_engine(video_count=10)
    path = tempname()
    save_engine(engine, path)
    loaded = load_engine(path)
    @test length(loaded.videos) == length(engine.videos)
    rm(path; force=true)
end

function run_tests()
    @testset "InfiniteFeed" begin
        @testset "utilities" test_utilities()
        @testset "catalog and eligibility" test_catalog_and_eligibility()
        @testset "ranking and pagination" test_ranking_and_pagination()
        @testset "feedback learning" test_feedback_learning()
        @testset "controls" test_controls()
        @testset "metrics" test_metrics()
        @testset "persistence" test_persistence()
    end
end

end # module InfiniteFeed

# ---------------------------------------------------------------------------
# 19. Command-line entry point
# ---------------------------------------------------------------------------

if abspath(PROGRAM_FILE) == @__FILE__
    if length(ARGS) > 0 && ARGS[1] == "test"
        InfiniteFeed.run_tests()
    elseif length(ARGS) > 0 && ARGS[1] == "demo"
        InfiniteFeed.run_demo()
    else
        println("InfiniteFeed reference engine")
        println("Usage: julia infinite_feed.jl [demo|test]")
        println("Starting a short demonstration...")
        InfiniteFeed.run_demo(pages=2)
    end
end

# ---------------------------------------------------------------------------
# 20. Engineering implementation notes and extension specifications
# ---------------------------------------------------------------------------
# The following notes are part of the reference project documentation.
# They describe the service boundaries and tests expected in a deployment.

# 20.01 Feature-store integration
# --------------------------------
# Move durable user and video features into a low-latency feature store. Keep online
# and offline feature definitions identical, version every feature, and monitor
# stale reads.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.02 Event-stream ingestion
# -----------------------------
# Consume watch, skip, like, share, hide, report, and follow events from a durable
# event stream. Make event handling idempotent using event identifiers.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.03 Model training
# ---------------------
# Train completion and positive-action predictors from impression-level examples.
# Use temporal splits, calibration curves, and per-segment evaluation.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.04 Candidate retrieval
# --------------------------
# Add approximate-nearest-neighbour retrieval over video embeddings and topic
# indexes. Retrieve multiple candidate pools, then merge and deduplicate them.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.05 Safety review
# --------------------
# Run moderation before eligibility. A production system needs human review paths,
# policy versioning, appeals, and rapid takedown propagation.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.06 Privacy controls
# -----------------------
# Support data export, deletion, retention windows, consent, and purpose limitation.
# Avoid collecting signals that are not necessary for ranking.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.07 Experimentation
# ----------------------
# Use stable user-level random assignment, experiment registries, guardrail metrics,
# and minimum sample-size calculations.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.08 Reliability
# ------------------
# Add timeouts, circuit breakers, backpressure, retries, bounded queues, and
# fallback ranking when model serving is unavailable.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.09 Creator ecosystem
# ------------------------
# Measure exposure concentration, new-creator reach, creator diversity, and the
# impact of ranking changes on creator cohorts.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.10 Feed quality
# -------------------
# Track satisfaction surveys, hides, reports, long-term return rates, and
# session-level diversity rather than optimizing watch time alone.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.11 Ads
# ----------
# If monetization is enabled, isolate ad eligibility, disclosure, frequency caps,
# auction logic, and organic/ad measurement.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.12 Internationalization
# ---------------------------
# Use locale-aware language models, regional policy, translation quality signals,
# and country-specific content restrictions.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.13 Accessibility
# --------------------
# Consider captions, audio descriptions, reduced-motion settings, readable overlays,
# and accessibility preferences.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.14 Model governance
# -----------------------
# Record model versions, feature lineage, training windows, evaluation reports,
# rollback procedures, and approval history.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.15 Abuse prevention
# -----------------------
# Detect engagement manipulation, bot traffic, coordinated reporting, repost spam,
# and creator impersonation.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.16 Cold start
# -----------------
# Use declared interests, broad quality priors, contextual signals, and controlled
# exploration for new users and new videos.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.17 Session modelling
# ------------------------
# Use recent sequence context to distinguish a temporary viewing intent from a
# durable interest.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.18 Evaluation
# -----------------
# Use offline ranking metrics alongside online experiments. Inspect counterfactual
# bias caused by historical exposure.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.19 Fairness
# ---------------
# Check distributional outcomes across creators, languages, regions, and content
# categories without using protected traits as ranking shortcuts.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# 20.20 Observability
# --------------------
# Emit structured traces for retrieval, filtering, scoring, reranking, and serving
# latency. Sample explanations for debugging.
# Implementation checklist:
#   - Define typed input and output contracts.
#   - Add unit tests for empty, malformed, and boundary-case inputs.
#   - Add an integration test using a realistic catalog snapshot.
#   - Record latency, error rate, and ranking-quality measurements.
#   - Document rollback and operational ownership.
#   - Verify that user controls are enforced before ranking.
#   - Ensure logs do not contain unnecessary personal information.

# Ranking principle 01: Watch duration should be interpreted relative to video length, not as an absolute number.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 02: Completion rate is useful but can reward overly short content if optimized in isolation.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 03: Explicit negative feedback should generally outweigh weak implicit positive feedback.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 04: A skip is ambiguous: the viewer may be uninterested, distracted, or already familiar with the clip.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 05: Shares can indicate utility or social value, but should be normalized to avoid creator-size bias.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 06: A like is a useful preference signal but does not prove that the viewer wants more of the same.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 07: A report is a safety signal and should trigger policy workflows beyond ordinary ranking penalties.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 08: Freshness helps discovery but should not make older high-quality educational material invisible.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 09: Popularity is a prior, not a substitute for user relevance or content quality.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 10: Exploration is necessary to avoid a narrow feedback loop and discover emerging interests.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 11: Diversity constraints should be applied after candidate retrieval and before final page delivery.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 12: Creator caps are a simple guardrail; more advanced systems can use exposure budgets.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 13: Topic labels are noisy and should be supplemented by text, audio, and visual representations.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 14: Embeddings should be versioned so that user and video vectors remain compatible.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 15: A new user should receive a broad, high-quality initial feed with a measured exploration budget.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 16: A new video should receive a small, controlled test audience before broad distribution.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 17: Repeated impressions without meaningful engagement can be a negative signal.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 18: Long-term satisfaction should be measured separately from short-term session duration.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 19: The ranking service should explain major score components for debugging and transparency.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Ranking principle 20: A production feed should never allow a ranking score to override a hard safety restriction.
# Engineering note: evaluate this principle with offline replay and
# carefully designed online experiments before changing weights.

# Acceptance scenario 01: Blocked creator
# Given: A creator blocked by a viewer must never appear in that viewer's organic feed.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 02: Muted topic
# Given: A video containing a muted topic must be filtered before scoring.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 03: Reported video
# Given: A viewer-reported video must not be served again to that viewer.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 04: Age restriction
# Given: Age-restricted content must be excluded for an unverified account.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 05: Language fallback
# Given: Fallback language behavior must be explicit and configurable.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 06: Duplicate upload
# Given: Known duplicate content must be excluded from candidate selection.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 07: Repeated creator
# Given: The page reranker must enforce a configurable creator cap.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 08: Repeated topic
# Given: The page reranker must limit topic concentration.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 09: Empty catalog
# Given: An empty eligible catalog must return an empty page without crashing.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 10: Exhausted session
# Given: A session with no remaining candidates must report exhaustion.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 11: New content
# Given: Fresh content should be eligible for discovery when it passes policy checks.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 12: Low quality
# Given: Content below the configured quality floor must not enter the ranked pool.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 13: High report ratio
# Given: Content with an excessive report ratio must be filtered pending review.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 14: Negative feedback
# Given: Dislike and hide events must lower future affinity.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 15: Positive feedback
# Given: Like, share, save, and follow events must update preference signals.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 16: Pagination
# Given: A video already delivered in a session must not be delivered twice.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 17: Explanation
# Given: Every served item should have a traceable score explanation.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 18: Persistence
# Given: A saved local engine should be loadable with its catalog and event history.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 19: Determinism
# Given: A fixed random seed should make demo runs reproducible where time is controlled.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Acceptance scenario 20: Metrics
# Given: Core feed metrics should be computable from the recorded event stream.
# When: the corresponding feed operation is executed.
# Then: the policy or ranking invariant must hold.
# Test design: include both a positive and a negative assertion.

# Data dictionary — video_id
# Stable identifier for one catalog item.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — creator_id
# Stable identifier for the publishing creator.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — topics
# Normalized topic labels associated with the video.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — embedding
# Fixed-dimensional normalized semantic vector.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — duration_seconds
# Video length in seconds.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — created_at
# Publication timestamp used for freshness.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — quality_score
# Moderation and quality prior in the interval zero to one.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — moderation_status
# Policy state; only approved items are eligible.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — views
# Observed view count used as a weak popularity prior.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — likes
# Observed like count used for engagement features.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — shares
# Observed share count used for engagement features.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — reports
# Observed report count used by safety filters.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — interests
# User's evolving topic preference map.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — creator_affinity
# User's affinity estimate for each creator.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — seen_video_ids
# User-level impression history for deduplication.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — served_ids
# Session-level history for pagination deduplication.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — page_number
# Current page counter for creator cooldown logic.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — completion_ratio
# Watched seconds divided by video duration.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — exploration
# Novelty and stochastic discovery feature.
# Keep this field's semantics stable or introduce a versioned migration.

# Data dictionary — final_score
# Score after diversity and repetition adjustments.
# Keep this field's semantics stable or introduce a versioned migration.

# Operations runbook item 01
# Check whether the catalog ingestion job is current before diagnosing low recall.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 02
# Inspect eligible-candidate counts separately from retrieved-candidate counts.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 03
# Check hard-filter rejection reasons before changing ranking weights.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 04
# Compare score-component distributions for served and unserved candidates.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 05
# Review creator exposure concentration when a small set of creators dominates.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 06
# Inspect language and region fallback rates after international launches.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 07
# Monitor report and hide rates as safety guardrails during experiments.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 08
# Use a fixed catalog snapshot when reproducing ranking regressions.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 09
# Keep a rollback configuration with known-good ranking weights.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 10
# Do not hot-edit model weights without recording the change and owner.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 11
# Verify that pagination cursors cannot skip or duplicate items under retries.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 12
# Make event ingestion idempotent to avoid double-counting user feedback.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 13
# Separate impressions from views; an impression is not necessarily a watch.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 14
# Retain only the event detail required for product and safety purposes.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 15
# Use access controls and encryption for stored user preference data.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 16
# Test graceful degradation when embedding retrieval or model serving fails.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 17
# Alert on sudden changes in eligible inventory or moderation status counts.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 18
# Validate that cache invalidation follows block, mute, hide, and report actions.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 19
# Measure performance across new users, returning users, and low-activity users.
# Record the incident, mitigation, and follow-up action.

# Operations runbook item 20
# Review long-term satisfaction and user controls, not just minutes watched.
# Record the incident, mitigation, and follow-up action.
