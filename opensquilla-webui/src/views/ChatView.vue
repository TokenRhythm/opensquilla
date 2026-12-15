<template>
  <div
    ref="chatRootRef"
    class="chat"
    :class="{
      'chat--new-landing': isNewChatLanding,
      'chat--drag-over': threadDragOver,
      'chat--plan-questionnaire-open': Boolean(dockedPlanQuestionnaire),
      'chat--composer-floating': composerFxEnabled && !isNewChatLanding,
      'chat--composer-collapsed': composerCollapsed
        && activePromptAnnotations.length === 0
        && composerFxEnabled
        && !isNewChatLanding,
    }"
    @dragenter="onChatDragEnter"
    @dragover="onChatDragOver"
    @dragleave="onChatDragLeave"
    @drop="onChatDrop"
  >
    <ConversationSurface :policy="conversationPolicy" :workbench-owner-session-key="workbenchOwnerKey">
    <div v-if="threadDragOver" class="chat-drop-overlay" role="status" aria-live="polite" aria-atomic="true">
      <div class="chat-drop-overlay__frame" aria-hidden="true"></div>
      <div class="chat-drop-overlay__beacon">
        <span class="chat-drop-overlay__glyph" aria-hidden="true">
          <Icon name="fileText" :size="30" />
          <Icon class="chat-drop-overlay__plus" name="plus" :size="12" />
        </span>
        <span class="chat-drop-overlay__copy">
          <span class="chat-drop-overlay__title">{{ t('chat.dropOverlayTitle') }}</span>
          <span class="chat-drop-overlay__hint">{{ t('chat.dropOverlayHint') }}</span>
        </span>
      </div>
    </div>

    <!-- Thread -->
    <div class="chat-body">
      <!-- Share-mode banner stays pinned above the scrolling thread. -->
      <div
        v-if="shareMode"
        ref="shareBannerRef"
        class="chat-share-banner"
        tabindex="-1"
        role="group"
        :aria-label="t('chat.shareSelectedMessages')"
        data-testid="share-banner"
      >
        <span class="chat-share-banner__hint">{{ t('chat.shareBannerHint') }}</span>
        <span class="chat-share-banner__count" role="status" aria-live="polite">{{ t('chat.shareSelectedCount', { count: selectedShareCount }) }}</span>
        <button
          type="button"
          class="chat-share-btn chat-share-btn--save"
          :disabled="selectedShareCount === 0 || shareSaving"
          :title="selectedShareCount === 0 ? t('chat.shareSelectAtLeastOne') : t('chat.shareSavePngHint')"
          @click="saveShareImage"
        >
          <Icon name="download" :size="14" />
          <span>{{ shareSaving ? t('chat.saving') : t('chat.savePng') }}</span>
        </button>
        <button type="button" class="chat-share-btn" :title="t('chat.shareCancelHint')" @click="endShareMode">
          {{ t('common.cancel') }}
        </button>
      </div>
      <div class="chat-thread-shell">
        <div
          v-if="forkTransition"
          class="chat-fork-transition-overlay"
          data-testid="chat-fork-transition-overlay"
        >
          <div
            class="chat-fork-transition-status"
            :class="{ 'chat-fork-transition-status--error': forkTransition.phase === 'error' }"
            :role="forkTransition.phase === 'error' ? 'alert' : 'status'"
            :aria-live="forkTransition.phase === 'error' ? 'assertive' : 'polite'"
            aria-atomic="true"
            data-testid="chat-fork-transition-status"
          >
            <span
              v-if="forkTransition.phase !== 'error'"
              class="chat-fork-transition-status__spinner"
              aria-hidden="true"
            />
            <Icon v-else name="info" :size="15" aria-hidden="true" />
            <span class="chat-fork-transition-status__copy">{{ forkTransition.phase === 'error'
              ? t('chat.forkOpenFailed')
              : forkTransition.phase === 'creating'
                ? t('chat.forkCreating')
                : forkTransition.phase === 'returning'
                  ? t('chat.forkReturning')
                  : t('chat.forkOpening') }}</span>
            <template v-if="forkTransition.phase === 'error'">
              <button
                type="button"
                class="btn btn--ghost chat-fork-transition-status__action"
                data-testid="chat-fork-retry"
                @click="retryForkTransition"
              >{{ t('chat.reloadSession') }}</button>
              <button
                type="button"
                class="btn btn--ghost chat-fork-transition-status__action"
                data-testid="chat-fork-return"
                @click="returnToForkParent"
              >{{ t('chat.forkReturnOriginal') }}</button>
            </template>
          </div>
        </div>
        <div
          ref="threadRef"
          class="chat-thread"
          :data-session-key="sessionKey"
          :class="{
            'chat-thread--temporary-empty': showTemporaryConversationEmpty,
            'chat-thread--reading-history': !autoScroll,
            'chat-thread--nonvirtualized': messageListRef && !messageListRef.isVirtualized(),
          }"
          role="region"
          tabindex="0"
          :aria-label="t('chat.conversation')"
          :aria-busy="isStreaming || forkInFlight"
          @scroll="onThreadScroll"
          @wheel.passive="onThreadWheel"
          @touchstart.passive="onThreadTouchStart"
          @touchmove.passive="onThreadTouchMove"
          @touchend.passive="onThreadTouchEnd"
          @touchcancel.passive="onThreadTouchEnd"
          @pointerdown="onThreadPointerDown"
          @pointermove="onThreadPointerMove"
          @pointerup="onThreadPointerEnd"
          @pointercancel="onThreadPointerEnd"
          @keydown="onThreadScrollKeydown"
        >
        <div ref="threadHeaderRef" class="chat-thread__header">
        <template v-if="isNewChatLanding">
          <div class="chat-landing-brand" :aria-label="t('chat.newChatBrand')">
            <EmptyStateChips
              :key="landingAgentId"
              :agent-id="landingAgentId"
              :suppressed="landingSuggestionsHidden"
              :disabled="landingSuggestionsDisabled"
              @pick="applyLandingSuggestion"
            />
          </div>
        </template>
        <ChatSessionRecoveryStatus
          v-if="!forkTransition && recoveryNoticeVisible && recoveryNoticeState && !chatSessionBootstrap.noticeDismissed.value"
          :state="recoveryNoticeState"
          :transport-state="gatewayConnectionState"
          :transport-phase="gatewayAccess.connectionPhase"
          :resume-source="gatewayAccess.resumeSource"
          :action="recoveryNoticeState.startsWith('live-') ? (chatSessionBootstrap.liveRecoveryRequiresReload.value ? 'reload-page' : 'retry-live') : 'retry-history'"
          :busy="chatSessionBootstrap.retryBusy.value"
          @dismiss="chatSessionBootstrap.dismissRecoveryNotice()"
          @retry="retrySessionRecoveryNotice"
        />
        <div v-if="showTemporaryConversationEmpty" class="chat-temporary-empty" data-testid="temporary-conversation-empty">
          <Icon name="chat" :size="32" aria-hidden="true" />
          <h2>{{ t('workbench.newPanel.assistantChat') }}</h2>
          <p>{{ t('workbench.assistantChat.temporaryHint') }}</p>
          <p class="chat-temporary-empty__keep">{{ t('workbench.assistantChat.temporaryKeepHint') }}</p>
        </div>
        <div
          v-else-if="!forkTransition && showConfirmedEmptySession"
          class="chat-empty"
        >
          {{ t('chat.noMessagesYet') }}
        </div>
        <HistoryLoadSentinel
          v-if="!isNewChatLanding && !forkTransition && !findContextMessages && !historyState.sessionMissing"
          :scroll-container="threadRef"
          :has-more="historyState.hasMore"
          :loading="historyState.loadingEarlier"
          :blocked="historyState.loading"
          :error="historyState.loadEarlierError"
          :failure="historyState.loadEarlierFailure"
          :metadata-limited="historyState.metadataLimited"
          :canonical-available="historyState.canonicalAvailable"
          :canonical-complete="historyState.canonicalComplete"
          :cursor="historyState.oldestCursor"
          :session-key="sessionKey"
          @load-earlier="loadEarlierHistory"
          @retry="retryHistory"
        />
        </div>

        <div
          v-if="!historyState.sessionMissing"
          class="chat-message-surface"
          :class="{ 'chat-message-surface--preview': forkTransition }"
          :inert="forkTransition || sessionViewCache.showingPreview.value ? true : undefined"
          :aria-hidden="forkTransition ? 'true' : undefined"
          :data-preview-session="forkTransition?.parentKey"
        >
        <div v-if="findContextMessages" class="chat-find-context" role="status">
          <span>{{ t('chat.find.historyContext') }}</span>
          <button type="button" @click="chatFind.close()">{{ t('chat.find.returnToConversation') }}</button>
        </div>
        <div
          v-if="findContextMessages && findPresentation.metadataLimited.value"
          class="chat-find-context"
          role="status"
          data-testid="chat-find-metadata-limited"
        >
          <span>{{ t('chat.earlierHistoryFailure.metadataLimited') }}</span>
        </div>
        <div v-if="findPresentation.sourceSnippet.value" class="chat-find-context" role="status">
          <span>{{ findPresentation.sourceSnippet.value }}</span>
        </div>
        <ChatMessageList
          ref="messageListRef"
          :bottom-padding="24"
          :layout-header="threadHeaderRef"
          :messages="forkTransition?.previewMessages || findDisplayMessages"
          :live-visualize-publications="forkTransition ? undefined : presentedLive.liveVisualizePublications"
          :find-fallback-index="findPresentation.fallbackIndex.value"
          :session-key="forkTransition?.parentKey || sessionKey"
          :content-cache-scope="deliveryIdentity"
          :content-cache-generation="sessionViewCache.generation.value"
          :preview-read-only="sessionViewCache.showingPreview.value"
          :scroll-container="threadRef"
          :virtualization-disabled="Boolean(forkTransition)"
          :artifact-navigation-items="sessionArtifacts"
          :workbench-enabled="workbenchEnabled"
          :workbench-resource-preview-enabled="attachmentWorkbenchPreviewEnabled"
          :workbench-resource-edit-enabled="attachmentWorkbenchEditEnabled"
          :workbench-attachment-resources="attachmentWorkbenchResources"
          :can-reuse-prompt-annotations="promptAnnotationDesktopAvailable"
          :share-mode="shareMode"
          :selected-message-ids="selectedShareMessageIds"
          :strip-time-prefix="stripTimePrefix"
          :render-markdown="renderMarkdown"
          :fmt-tok="fmtTok"
          :subagent-summary="subagentSummary"
          :subagent-body="subagentBody"
          :tool-call-groups="toolCallGroups"
          :is-tool-group-open="isToolGroupOpen"
          :is-tool-item-open="isToolItemOpen"
          :tool-group-status-text="toolGroupStatusText"
          :tool-status-text="toolStatusText"
          :tool-secondary-text="toolSecondaryText"
          :copy-message="copyMessage"
          :download-attachment="downloadAttachment"
          :fork-busy="forkInFlight"
          :sandbox-resume-turn-id="sandboxResumeTurnId"
          :plan-action-pending="planCardPendingAction"
          :plan-actions-disabled="planActionsDisabled"
          :plan-presentations="planPresentations"
          :plan-presentation-available="planPresentationAvailable"
          :plan-presentation-pending="planPresentationPending"
          :is-streaming="!findContextMessages && isStreaming"
          :follow-live-edge="!chatFind.open.value && autoScroll"
          :scroll-epoch="scrollEpoch"
          :restored-viewport="sessionViewCache.restoredViewport.value"
          :goal="currentGoalRun"
          :goal-elapsed="goalLastElapsed"
          :goal-removable="!shareMode && !forkTransition"
          :goal-busy="goalBusy"
          :resolve-session-availability="resolveCreatedSessionAvailability"
          :resolve-workspace-preview-resource="resolveWorkspacePreviewResource"
          @fork-conversation="forkConversation"
          @edit-message="editMessage"
          @edit-attachment="editAttachmentResource"
          @preview-attachment="previewAttachmentResource"
          @preview-image="previewImageAttachment"
          @reuse-prompt-annotation="reusePromptAnnotation"
          @regenerate-message="handleRegenerateMessage"
          @toggle-share-message="toggleShareMessage"
          @download-artifact="downloadArtifact"
          @open-artifact="openArtifact"
          @toggle-tool-group="toggleToolGroup"
          @toggle-tool-item="toggleToolItem"
          @details-disclosure="(message, open) => historyDetails.setExpanded(message.contentRef, open)"
          @content-hydrated="chatHistory.reconcileHydratedContent"
          :load-history-details="message => historyDetails.setExpanded(message.contentRef, true)"
          @show-tool-result="showToolResultModal"
          @open-session="openReferencedSession"
          @resolve-interrupt="resolveInterrupt"
          @extend-interrupt="extendInterrupt"
          @clarify-submit="submitClarify"
          @clarify-dismiss="dismissClarify"
          @resume-sandbox="resumeSandbox"
          @plan-implement-current="implementCurrentPlan"
          @plan-implement-new="implementPlanInNewTask"
          @plan-replan="beginPlanRevision"
          @plan-presentation-change="chatPlans.setPresentation"
          @goal-clear="clearGoal"
        >
          <template #router-strip="{ message: msg }">
            <RouterFxStrip v-if="shouldRenderRouterStrip(msg)" :message="msg" />
          </template>
          <template v-if="!findContextMessages" #trailing>

        <!-- Manual or turn-boundary compaction has no assistant turn to own
             it. Keep one quiet transcript maintenance row instead of a
             floating success card or a second task-like animation. -->
        <div
          v-if="compactStatus.visible && !compactStatus.compactionId"
          class="chat-compaction-event"
          :class="{
            'chat-compaction-event--running': compactStatus.isBusy,
            'chat-compaction-event--failed': compactStatus.tone === 'err',
          }"
          data-testid="compaction-event"
          :data-compaction-id="compactStatus.compactionId"
          :data-status="compactStatus.status"
          :data-source="compactStatus.source"
          :data-durability="compactStatus.durability"
          data-placement="turn-boundary"
          :role="compactStatus.tone === 'err' ? 'alert' : 'status'"
          :aria-live="compactStatus.tone === 'err' ? 'assertive' : 'polite'"
          aria-atomic="true"
        >
          <CompactionRecoveryMarker v-if="temporaryCompactionRecovery" />
          <span v-else class="chat-compaction-event__marker" aria-hidden="true" />
          <span class="chat-compaction-event__title">{{ temporaryCompactionRecovery ? t('chat.compact.compacted') : compactStatus.message }}</span>
          <span v-if="compactStatus.detail && !temporaryCompactionRecovery" class="chat-compaction-event__detail">
            {{ compactStatus.detail }}
          </span>
        </div>
        <!-- Durable goal outcome line at the transcript tail: once a goal
             reaches a terminal state the ribbon above the composer fades,
             but the conversation keeps a small "Goal complete · 6m 52s"
             record where the work ended. -->
        <GoalOutcomeNotice
          v-if="goalOutcomeGoal && !goalOutcomeHasMessageAnchor"
          :goal="goalOutcomeGoal"
          :elapsed="goalLastElapsed"
          :removable="!shareMode && !forkTransition"
          :busy="goalBusy"
          @clear="clearGoal"
        />
        <PlanCard
          v-if="currentPlan && !currentPlanInHistory"
          :plan="currentPlan"
          :disabled="planActionsDisabled"
          :pending-action="planCardPendingAction"
          :dismissed="planPresentations[currentPlan.revisionId]?.dismissed"
          :presentation-available="planPresentationAvailable"
          :presentation-busy="Boolean(planPresentationPending)"
          @implement-current="implementCurrentPlan"
          @implement-new="implementPlanInNewTask"
          @replan="beginPlanRevision"
          @presentation-change="chatPlans.setPresentation"
        />

        <SkillLoadStatus v-if="presentedLive.visible" standalone :receipts="presentedLive.skillLoads" />

        <ConversationLiveEdge
          :visible="presentedLive.visible"
          :session-key="sessionKey"
          :continuity-key="presentedLive.liveActivityContinuityKey"
          :executing="presentedLive.liveActivityExecuting"
          :step-count="presentedLive.liveActivityStepCount"
          :failure-count="presentedLive.liveActivityFailureCount"
          :phase-label="presentedLive.liveActivityPhaseLabel"
          :phase-announcement="presentedLive.liveActivityPhaseAnnouncement"
          :phase-waiting="presentedLive.liveActivityWaiting"
          :elapsed-label="presentedLive.streamTurnElapsed"
          :stale="presentedLive.streamActivityStale"
          :queued="presentedLive.queued"
          :has-unified-activity-order="presentedLive.liveHasUnifiedActivityOrder"
          :display-projection="presentedLive.liveActivityDisplayProjection"
          :timeline-items="presentedLive.liveActivityTimelineItems"
          :reasoning-blocks="presentedLive.liveReasoningBlocks"
          :reasoning-collapse-active="presentedLive.liveReasoningCollapseActive"
          :tool-input-previews="presentedLive.toolInputPreviews"
          :tool-state-scope="presentedLive.liveToolStateScope"
          :answer-part="presentedLive.liveAnswerPart"
          :visualize-receipts="presentedLive.liveVisualizeReceipts"
          :current-phase-code="presentedLive.liveCurrentPhaseCode"
          :artifacts="presentedLive.liveArtifacts"
          :navigation-artifacts="sessionArtifacts"
          :prefer-workbench="workbenchEnabled"
          :render-markdown="renderMarkdown"
          :is-tool-group-open="isToolGroupOpen"
          :is-tool-item-open="isToolItemOpen"
          :tool-group-status-text="toolGroupStatusText"
          :tool-status-text="toolStatusText"
          :tool-secondary-text="toolSecondaryText"
          :tool-elapsed-text="presentedToolElapsedText"
          :pending-interrupt-parts="presentedLive.livePendingInterruptParts"
          @toggle-group="toggleToolGroup"
          @toggle-item="toggleToolItem"
          @show-result="showToolResultModal"
          @resolve="resolveInterrupt"
          @extend="extendInterrupt"
          @clarify-submit="(fields, request) => submitClarify(fields, request)"
          @clarify-dismiss="dismissClarify"
          @download="downloadArtifact"
          @open="openArtifact"
        />
        <!-- Soft long-running banner: content events crossed the high watchdog
             threshold while no backend-deadline-owned phase (tool, approval,
             ensemble) explains it. "Keep waiting" suppresses this silence
             episode; "Interrupt" uses the composer stop path. -->
        <ChatStallNotice
          v-if="stallActive"
          :seconds="stallSeconds"
          @wait="stallWatchdog.dismiss()"
          @interrupt="onStop"
        />

        <!-- Stop is acknowledged locally before the Gateway reaches terminal.
             Keep the composer usable while making that settlement phase explicit. -->
        <div v-if="isStopPending && answerRevealOpen" class="msg-ai thinking" role="status" aria-live="polite">
          <div class="msg-ai-main">
            <div class="thinking-status">
              <span class="stream-activity-dot" aria-hidden="true" />
              <span class="thinking-elapsed">{{ t('chat.stoppingResponse') }}</span>
            </div>
          </div>
        </div>

        <!-- Thinking indicator -->
        <div v-else-if="thinkingVisible && answerRevealOpen && sessionViewCache.ready.value && !sessionViewCache.showingPreview.value" class="msg-ai thinking" role="status" aria-live="polite">
          <div class="msg-ai-main">
            <div class="thinking-status">
              <span class="stream-activity-dot" aria-hidden="true" />
              <span class="thinking-elapsed activity-shimmer" aria-live="off">{{ thinkingText }}</span>
            </div>
          </div>
        </div>

        <div ref="bottomSentinelRef" class="chat-bottom-sentinel" aria-hidden="true" />
          </template>
        </ChatMessageList>
        </div>
        </div>
        <ConversationMinimap
          v-if="!isNewChatLanding && !shareMode && !forkTransition && !findContextMessages"
          ref="conversationMinimapRef"
          :messages="visibleRenderedMessages"
          :scroll-container="threadRef"
          :virtualizer="messageListRef"
          :strip-time-prefix="stripTimePrefix"
          :session-key="sessionKey"
          :history-has-more="historyState.hasMore"
          @navigate="onHistoryNavigate"
          @navigate-end="onHistoryNavigateEnd"
        />
      </div>
    </div>

    <!-- Composer dock: positioning context so the slash menu anchors directly
         above the composer in any layout. The new-chat landing centers the
         composer instead of pinning it to the bottom, so the menu must not
         anchor to the chat container's bottom edge. -->
    <div class="chat-composer-dock">
    <!-- Durable execution progress belongs to the work surface, not to the
         transcript. Keeping it immediately above the composer also lets a
         execution surfaces reuse this dock across multiple turns. -->
    <Transition name="plan-run-dock">
      <div v-if="executionDockRun" class="plan-run-dock">
        <PlanRunRibbon
          :run="executionDockRun"
          :cancel-busy="planActionPending === 'cancel-run'"
          :disabled="planModeBusy || planActionPending !== null"
          @cancel="cancelActivePlanRun"
          @focus-return="focusComposerAfterPlanRun"
        />
      </div>
    </Transition>
    <!-- Long-running goal progress lives in the same dock as plan execution so
         the active objective stays visible above the composer across turns. -->
    <Transition name="plan-run-dock">
      <div
        v-if="ordinaryTaskProgress?.steps.length && !executionDockRun && !activeGoalRun && !shareMode"
        class="plan-run-dock"
        :data-task-progress-id="taskProgress.taskId.value"
      >
        <TaskProgressRibbon
          :task-id="taskProgress.taskId.value"
          :progress="ordinaryTaskProgress"
          :cancel-busy="isStopPending"
          :disabled="!canStop"
          @cancel="onStop"
          @focus-return="focusComposerAfterPlanRun"
        />
      </div>
    </Transition>
    <Transition name="goal-run-dock">
      <div v-if="activeGoalRun" ref="goalRunDockRef" class="goal-run-dock">
        <GoalRibbon
          :goal="activeGoalRun"
          :elapsed="goalElapsed"
          :busy="goalBusy"
          :plan-mode-active="initialCollaborationMode === 'plan'"
          :connection-takeover-available="goalConnectionTakeoverAvailable"
          :reattaching="goalReattaching"
          @edit="editGoalFromRibbon"
          @pause="pauseGoal"
          @resume="resumeGoal"
          @takeover="takeOverGoalConnection"
          @clear="clearGoal"
        />
      </div>
    </Transition>
    <!-- Jump-to-latest: floats above the composer once the reader has scrolled up
         off the live edge, so a long streaming answer is never lost below the fold. -->
    <Transition name="jump-latest">
      <button
        v-if="showJumpToLatest"
        ref="jumpToLatestButtonRef"
        type="button"
        class="chat-jump-latest"
        :aria-label="t('chat.jumpToLatest')"
        :title="t('chat.jumpToLatest')"
        @click="jumpToLatest"
      >
        <Icon name="chevronRight" :size="14" class="chat-jump-latest__icon" />
        <span>{{ t('chat.latest') }}</span>
      </button>
    </Transition>

    <PendingQueue
      :items="pendingQueue"
      :max-pending="maxPending"
      :reorder-enabled="canReorderPendingQueue"
      :reorder-pending="pendingQueueReorderPending"
      :image-blocked-message="queuedImageSendBlockedMessage"
      :steer-available="sameTurnSteerAvailable"
      :durable-steer-available="turnCommands.supports('durable-steer')"
      :steer-unavailable-message="sameTurnSteerUnavailableMessage"
      :delivery-identity="gatewayAccess.deliveryIdentity"
      :offline="!gatewayAccess.isAvailable"
      :auto-send-paused="pendingAutoSendPaused"
      :followup-available="canSendPendingFollowup"
      :has-active-turn="isStreaming || !!taskOwnership.runningTaskId.value"
      :stopping="isStopPending"
      @clear="clearPendingQueue"
      @edit="editPendingMessage"
      @restore-annotations="restorePendingAnnotations"
      @remove="removePendingChip"
      @reorder="reorderPendingItem"
      @reorder-end="endPendingReorder"
      @reorder-start="beginPendingReorder"
      @steer="steerPendingMessage"
      @send="sendPendingMessage"
      @resume="resumePendingAutoSend"
    />

    <div
      v-if="dockedPlanQuestionnaire"
      class="plan-questionnaire-dock"
      @wheel="handlePlanQuestionnaireWheel"
      @touchstart.passive="onPlanQuestionnaireTouchStart"
      @touchmove="onPlanQuestionnaireTouchMove"
      @touchend.passive="onPlanQuestionnaireTouchEnd"
      @touchcancel.passive="onPlanQuestionnaireTouchEnd"
    >
      <ClarifyCard
        :request="dockedPlanQuestionnaire"
        :submitted="clarifySubmitted"
        :busy="clarifyBusy"
        :error="clarifyError"
        :docked="true"
        @submit="submitClarify"
      />
    </div>

    <ChatDeliveryRecoveryStatus
      v-if="!forkTransition && !shareMode"
      :entries="chatSend.deliveryRecoveryEntries.value"
      :checking-ids="chatSend.checkingDeliveryIds.value"
      @check="chatSend.checkDelivery"
    />
    <ChatModelSetupNotice v-if="!shareMode" />
    <ChatComposer
      ref="composerRef"
      v-model="composerText"
      :attachments="pendingAttachments"
      :local-paths="localPaths"
      :busy-send-mode="busySendMode"
      :has-send-content="composerHasSendContent"
      :send-pending="chatSend.sendPending.value"
      :send-disabled="chatSend.sendHydrationBlocked.value"
      :is-streaming="isStreaming"
      :can-stop="canStop"
      :show-stop="showStableStop || showCachedStop"
      :stop-targets-plan-run="composerStopsPlanRun"
      :stop-pending="planActionPending === 'cancel-run'"
      :is-new-landing="isNewChatLanding"
      :placeholder="composerPlaceholder"
      :send-button-title="sendButtonTitle"
      :send-blocked-message="composerSendBlockedMessage"
      :show-send-blocked-tooltip="composerSendBlockedTooltip"
      :show-image-input-warning="!forkTransition && !modelRoutingMutationBusy
        && imageInputAdmission === 'blocked' && Boolean(modelImageSendBlockedMessage)"
      :input-disabled="Boolean(dockedPlanQuestionnaire)
        || Boolean(forkTransition)
        || historyState.sessionMissing"
      :run-mode="runMode"
      :allowed-run-modes="composerAllowedRunModes"
      :safe-setup-available="composerSafeSetupAvailable"
      :run-mode-locked="runModeLocked"
      :run-mode-lock-message="t('chat.composer.runModeLocked')"
      :mounted-expert-label="mountedExpertLabel"
      :session-routing-mode="sessionViewCache.presentation.value?.modelRoutingMode ?? modelRoutingMode"
      :session-routing-busy="modelRoutingMutationBusy"
      :session-routing-control-blocked="preparingHostSession || goalBusy || modelRoutingSettingsBusy || sessionViewCache.showingPreview.value"
      :session-routing-available="sessionRoutingAvailable"
      :session-model-name="sessionViewCache.showingPreview.value ? sessionViewCache.presentation.value?.sessionModelName : sessionModelName"
      :is-new-task="isProvisionalDraftSession()"
      :model-selection-available="sessionViewCache.presentation.value?.modelSelectionAvailable ?? composerModelSelectionAvailable"
      :available-models="newTaskModels"
      :model-selection="sessionViewCache.showingPreview.value ? sessionViewCache.presentation.value?.modelSelection : composerModelSelection"
      :default-model="composerDefaultModel"
      :models-loading="newTaskModelsLoading"
      :models-error="newTaskModelsError"
      :model-provider-errors="newTaskModelsProviderErrors"
      :model-selection-disabled-reason="sessionViewCache.showingPreview.value ? 'busy' : composerModelDisabledReason"
      :goal-draft-armed="goalDraftArmed"
      :goal-mode-available="goalUiAvailable"
      :goal-mode-busy="goalBusy || planModeBusy || replanActive"
      :goal-mode-existing="goalComposerExisting"
      :add-menu-avoid-element="goalRunDockRef"
      :browser-use-available="browserUseAvailable"
      :voice-busy="voiceBusy"
      :voice-recording="voiceRecording"
      :voice-ready="voiceReady"
      :project-workspace="activeWorkspace"
      :project-workspace-status="activeWorkspacePresentationStatus"
      :project-binding-busy="projectBindingBusy || workbenchSessionPreparing || sessionHasActiveWork || goalBusy || planModeBusy || modelRoutingSettingsBusy"
      :project-status-message="activeProjectStatusMessage"
      :prompt-annotations="activePromptAnnotations"
      :selected-skills="selectedSkills"
      :skill-positions="skillPositions"
      :draft-key="draftSessionKey"
      :palette-id="slashPaletteId"
      :skill-palette-items="composerSkillItems"
      :skills-loading="skillsLoading"
      :skills-error="skillsError"
      :palette-open="slashOpen"
      :palette-active-index="slashIdx"
      :has-context="Boolean(visualizeDraft.snapshot.value)"
      :can-close-project="isDraftRoute() && pendingWorkspaceId !== null"
      :can-choose-project="gatewayAccess.canChooseProject"
      :can-choose-expert="canChooseExpert"
      :plan-mode-available="planUiAvailable"
      :collaboration-mode="collaboration.mode"
      :plan-mode-busy="planModeBusy || workbenchSessionPreparing"
      :plan-mode-disabled="planActionPending !== null"
      :plan-mode-applies-next-turn="planModeAppliesNextTurn"
      :replan-active="replanActive"
      :prompt-cache-keepalive-available="promptCacheKeepaliveAvailable"
      :prompt-cache-keepalive-session-ready="promptCacheKeepaliveSessionReady"
      :prompt-cache-keepalive-status="promptCacheKeepaliveStatus"
      :collapsed="composerCollapsed && composerFxEnabled && !isNewChatLanding"
      :floating="composerFxEnabled && !isNewChatLanding"
      @expand="expandComposer"
      @composition-change="composing = $event; !$event && handleSlashInput()"
      @beforeinput="onTextareaBeforeInput"
      :choose-attachments="chooseAttachments"
      :choose-local-file-paths="localPathPicker.choose"
      :local-paths-available="localPathPicker.available.value"
      :local-paths-busy="localPathPicker.busy.value"
      @file-change="onFileInputChange"
      @input="onTextareaInput"
      @keydown="onTextareaKeydown"
      @remove-attachment="removeAttachment"
      @remove-local-path="removeLocalPath"
      @remove-skill="selectedSkills = selectedSkills.filter(skill => skill.instanceId !== $event)"
      @positions-change="skillPositions = $event"
      @select-skill="selectComposerSkill"
      @retry-attachment="retryAttachment"
      @preview-image="previewPendingImage"
      @set-busy-send-mode="busySendMode = $event"
      @set-run-mode="setComposerRunMode"
      @refresh-run-mode-availability="sandboxReadinessRefresh.refreshOnOpen"
      @set-session-routing-mode="setComposerSessionRoutingMode"
      @select-model="setComposerModel"
      @refresh-models="refreshComposerModels"
      @open-model-settings="openComposerModelSettings"
      @set-collaboration-mode="setCollaborationMode"
      @arm-goal="void activateGoalComposerMode()"
      @select-browser-use="void selectBrowserUse()"
      @open-add-menu="prepareAddMenu"
      @disarm-goal="disarmGoalMode"
      @cancel-replan="cancelPlanRevision"
      @voice-input="onVoiceInput"
      @voice-setup="onVoiceSetup"
      @export-markdown="exportMarkdown"
      @send="onComposerSend"
      @stop="onComposerStop"
      @choose-project="openProjectPicker"
      @close-project="closeProjectDraft"
      @choose-expert="openExpertPicker"
      @update-prompt-annotation="updatePromptAnnotation"
      @discard-prompt-annotation="discardPromptAnnotation"
      @jump-prompt-annotation="jumpPromptAnnotation"
      @open-prompt-cache-keepalive="promptCacheKeepaliveOpen = true"
      @refresh-prompt-cache-keepalive="void refreshPromptCacheKeepaliveStatus()"
    >
      <template #palette>
        <div v-if="slashOpen" ref="slashMenuRef">
          <ChatSlashPalette :palette-id="slashPaletteId" :items="filteredSlashCmds" :active-index="slashIdx"
            :loading="skillsLoading" :error="skillsError" :selected-skills="selectedSkills"
            :composer-element="composerRef?.editorElement()?.closest<HTMLElement>('.chat-input-panel')"
            @close="closeSlashMenu(); composerRef?.focusTextarea()" @choose="completeSlashCmd" />
        </div>
      </template>
      <template #context>
        <VisualizeContextChip v-if="visualizeDraft.snapshot.value" :snapshot="visualizeDraft.snapshot.value" @remove="visualizeDraft.clear" />
      </template>
    </ChatComposer>
    <SandboxSetupDialog
      :open="composerSandboxSetupOpen"
      :pending="sandboxSetupPending"
      :outcome="sandboxSetupOutcome"
      :repair-identity="sandboxIdentityRepairRequired"
      @cancel="cancelComposerSandboxSetup"
      @background="runComposerSandboxSetupInBackground"
      @confirm="void confirmComposerSandboxSetup()"
    />
    <ProjectWorkspacePickerDialog
      v-if="gatewayAccess.canChooseProject"
      :open="projectPickerOpen"
      :enabled="gatewayAccess.canChooseProject"
      :session-key="sessionKey"
      :initial-path="activeWorkspace?.path"
      @close="cancelDraftProjectChoice"
      @choose="chooseProjectPath"
    />
    <ChatExpertPickerDialog
      v-if="canChooseExpert"
      :open="expertPickerOpen"
      :enabled="canChooseExpert"
      :anchor="expertPickerAnchor"
      @close="expertPickerOpen = false"
      @choose="chooseExpertAgent"
      @browse="browseExpertMarket"
    />
    </div>

    <ToolResultModal
      :open="toolResultModal.open"
      :title="toolResultModal.title"
      :content="toolResultModal.content"
      :context="toolResultModal.context"
      :session-key="sessionKey"
      @close="toolResultModal.open = false"
    />

    <DeliverablesDrawer
      :open="deliverablesOpen"
      :artifacts="sessionArtifacts"
      :session-key="sessionKey"
      @close="closeDeliverables"
      @download="downloadArtifact"
    />

    <SharePreviewModal
      :open="!!sharePreview"
      :image-url="sharePreview?.url || ''"
      :filename="sharePreview?.filename || ''"
      :theme="shareTheme"
      :copy-supported="copySupported"
      :busy="shareSaving"
      @close="closeSharePreview"
      @download="onShareDownload"
      @copy="onShareCopy"
      @set-theme="onShareSetTheme"
    />

    <PromptCacheKeepaliveDialog
      v-if="promptCacheKeepaliveAvailable"
      :open="promptCacheKeepaliveOpen"
      :session-key="sessionKey"
      @close="promptCacheKeepaliveOpen = false"
      @saved="onPromptCacheKeepaliveSaved"
    />

    <!-- Persistent completion announcer: the live block's role="status" phase
         label unmounts with the block when streaming ends, so on its own the
         settle would never reach a screen reader. This region stays mounted
         across the streaming boundary; it fills when a live turn settles and
         clears when the next turn starts so repeat turns announce again. -->
    <span class="chat-turn-settled-announcer" role="status" aria-live="polite">{{ turnSettledAnnouncement }}</span>
    </ConversationSurface>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, provide, inject, onMounted, onUnmounted, onScopeDispose, nextTick, useId, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { GATEWAY_ACCESS_KEY } from '@/modules/gatewayAccess'
import {
  SESSION_DIRECTORY_KEY,
  SessionDirectoryError,
} from '@/modules/sessionDirectory'
import { SESSION_LIFECYCLE_KEY } from '@/modules/sessionLifecycle'
import { PENDING_INPUT_QUEUE_KEY } from '@/modules/pendingInputQueue'
import { APP_SETTINGS_KEY } from '@/modules/appSettings'
import { PROVIDER_CONFIGURATION_KEY } from '@/modules/providerConfiguration'
import {
  SANDBOX_RUNTIME_KEY,
  type SandboxChatRuntime,
} from '@/modules/sandboxRuntime'
import { SETUP_WORKFLOW_KEY } from '@/modules/setupWorkflow'
import { ARTIFACT_WORKBENCH_KEY } from '@/modules/artifactWorkbench'
import { useSetupStatus } from '@/composables/setup/useSetupStatus'
import { useAppStore } from '@/stores/app'
import { useSandboxSetupStore } from '@/stores/sandboxSetup'
import { useArtifactPromptAnnotationsStore } from '@/stores/artifactPromptAnnotations'
import { pageAnnotationSnapshots, assertPageContextWithinLimits } from '@/types/pageContext'
import { useWorkbenchResourcesStore } from '@/stores/workbenchResources'
import { useWorkbenchStore } from '@/workbench/store'
import { usePlatform } from '@/platform'
import { useBrowserAutomationState } from '@/composables/chat/useBrowserAutomationState'
import {
  focusArtifactPromptAnnotation,
  notifyPageAnnotationsSent,
  reuseArtifactPromptAnnotation,
} from '@/workbench/promptAnnotations'
import ConversationLiveEdge from '@/components/chat/ConversationLiveEdge.vue'
import CompactionRecoveryMarker from '@/components/chat/CompactionRecoveryMarker.vue'
import ConversationSurface from '@/components/chat/ConversationSurface.vue'
import { MAIN_CONVERSATION_POLICY, conversationSlashActionAllowed, type ConversationPolicy } from '@/modules/conversationPolicy'
import PromptCacheKeepaliveDialog from '@/components/chat/PromptCacheKeepaliveDialog.vue'
import DeliverablesDrawer from '@/components/chat/DeliverablesDrawer.vue'
import ChatComposer from '@/components/chat/ChatComposer.vue'
import VisualizeContextChip from '@/components/chat/VisualizeContextChip.vue'
import { acceptsVisualizeContext, useVisualizeDraft } from '@/visualize/useVisualizeDraft'
import ChatModelSetupNotice from '@/components/chat/ChatModelSetupNotice.vue'
import ProjectWorkspacePickerDialog from '@/components/ProjectWorkspacePickerDialog.vue'
import ChatExpertPickerDialog from '@/components/chat/ChatExpertPickerDialog.vue'
import { MARKET_CATALOG_KEY } from '@/modules/marketCatalog'
import ChatMessageList from '@/components/chat/ChatMessageList.vue'
import ChatSessionRecoveryStatus from '@/components/chat/ChatSessionRecoveryStatus.vue'
import { useChatRecoveryNotice } from '@/composables/chat/useChatRecoveryNotice'
import ChatStallNotice from '@/components/chat/ChatStallNotice.vue'
import ClarifyCard from '@/components/chat/ClarifyCard.vue'
import ConversationMinimap from '@/components/chat/ConversationMinimap.vue'
import EmptyStateChips from '@/components/chat/EmptyStateChips.vue'
import { VISUALIZE_CONVERSATION_KEY } from '@/visualize/types'
import { visualizeReceipts } from '@/visualize/receipts'
import GoalRibbon from '@/components/chat/GoalRibbon.vue'
import TaskProgressRibbon from '@/components/chat/TaskProgressRibbon.vue'
import { useChatTaskProgress } from '@/composables/chat/useChatTaskProgress'
import GoalOutcomeNotice from '@/components/chat/GoalOutcomeNotice.vue'
import PendingQueue from '@/components/chat/PendingQueue.vue'
import PlanCard from '@/components/chat/PlanCard.vue'
import PlanRunRibbon from '@/components/chat/PlanRunRibbon.vue'
import RouterFxStrip from '@/components/chat/RouterFxStrip.vue'
import SharePreviewModal from '@/components/chat/SharePreviewModal.vue'
import SandboxSetupDialog from '@/components/sandbox/SandboxSetupDialog.vue'
import ToolResultModal from '@/components/chat/ToolResultModal.vue'
import Icon from '@/components/Icon.vue'
import HistoryLoadSentinel from '@/components/HistoryLoadSentinel.vue'
import type { ChatMessageListVirtualizer } from '@/types/chatVirtualizer'
import { useChatApprovals } from '@/composables/chat/useChatApprovals'
import { useChatAttachments } from '@/composables/chat/useChatAttachments'
import { useLocalPathPicker } from '@/composables/chat/useLocalPathPicker'
import { useChatCompaction } from '@/composables/chat/useChatCompaction'
import { useChatComposerShortcuts } from '@/composables/chat/useChatComposerShortcuts'
import { useMountedExpert } from '@/composables/chat/useMountedExpert'
import { useDeliverableUpdateIndicator } from '@/composables/chat/useDeliverableUpdateIndicator'
import { useChatRouteHeaderBridge, type ChatRouteHeaderAction } from '@/composables/chat/useChatRouteHeaderBridge'
import { configureWorkbenchSessionCollaboration, configureWorkbenchSessionRouting, useWorkbenchSessionPreparation } from '@/composables/chat/useWorkbenchSessionPreparation'
import { useChatFind } from '@/composables/chat/useChatFind'
import { useCopyFeedback } from '@/composables/chat/useCopyFeedback'
import { useChatFindPresentation } from '@/composables/chat/useChatFindPresentation'
import { isChatFindShortcut } from '@/utils/chat/chatFindShortcut'
import { SESSION_MESSAGE_SEARCH_KEY } from '@/modules/sessionMessageSearch'
import {
  goalHasRenderedTerminalAnchor,
  goalStatusIsTerminal,
  type GoalSetAcceptedPayload,
  type GoalSnapshot,
  useChatGoals,
} from '@/composables/chat/useChatGoals'
import { useChatDraftPersistence, createMemoryChatDraftStorage } from '@/composables/chat/useChatDraftPersistence'
import { useLocalPathDraft } from '@/composables/chat/useLocalPathDraft'
import { useChatElevatedMode } from '@/composables/chat/useChatElevatedMode'
import { useChatFeatureToggles } from '@/composables/chat/useChatFeatureToggles'
import { useChatSessionRouting } from '@/composables/chat/useChatSessionRouting'
import { useLastManualChatSelection, type LastManualChatSelection } from '@/composables/chat/useLastManualChatSelection'
import { useStableStopControl } from '@/composables/chat/useStableStopControl'
import { readDraftRoutingMode, useNewTaskModelSelection, type NewTaskModelSelection } from '@/composables/chat/useNewTaskModelSelection'
import { SESSION_ROUTING_KEY, type SessionRouting } from '@/modules/sessionRouting'
import { USAGE_REPORTING_KEY, type UsageReporting } from '@/modules/usageReporting'
import SkillLoadStatus from '@/components/chat/SkillLoadStatus.vue'
import { mergeSkillLoad, type SkillLoadReceipt } from '@/types/skillLoads'
import ChatSlashPalette from '@/components/chat/ChatSlashPalette.vue'
import { SKILL_CATALOG_KEY } from '@/modules/skillCatalog'
import type { SelectedSkillRef } from '@/types/selectedSkills'
import { localPathPresentation } from '@/types/localPathReferences'
import { readSkillTaskPrefill } from '@/composables/skills/skillTaskPrefill'
import { COMMAND_CATALOG_KEY, type CommandCatalog } from '@/modules/commandCatalog'
import { PROMPT_CACHE_LEASE_KEY, type PromptCacheLease } from '@/modules/promptCacheLease'
import {
  CLARIFICATION_SUBMISSION_KEY,
  type ClarificationSubmission,
} from '@/modules/clarificationSubmission'
import { SESSION_MAINTENANCE_KEY, type SessionMaintenance } from '@/modules/sessionMaintenance'
import { TURN_COMMANDS_KEY, type TurnCommands } from '@/modules/turnCommands'
import { DURABLE_DELIVERY_KEY } from '@/modules/delivery'
import { APPROVAL_CENTER_KEY, type ApprovalCenter } from '@/modules/approvalCenter'
import { GOAL_CENTER_KEY, type GoalCenter } from '@/modules/goalCenter'
import { GOAL_CONTINUITY_KEY, type GoalContinuity } from '@/modules/goalContinuity'
import { useChatHistory } from '@/composables/chat/useChatHistory'
import ChatDeliveryRecoveryStatus from '@/components/chat/ChatDeliveryRecoveryStatus.vue'
import { useChatHistoryDetails } from '@/composables/chat/useChatHistoryDetails'
import { useChatMarkdownExport } from '@/composables/chat/useChatMarkdownExport'
import { recoverMessageAttachments } from '@/utils/chat/regenerateAttachments'
import { useChatMessageActions, type RegenerateInputPayload } from '@/composables/chat/useChatMessageActions'
import { useChatMessageContent } from '@/composables/chat/useChatMessageContent'
import {
  resolveChatHeaderTitle,
  useChatSessionTitles,
} from '@/composables/chat/useChatSessionTitles'

import {
  useChatPendingQueue,
  type PendingQueueOwnerContext,
} from '@/composables/chat/useChatPendingQueue'
import { useChatShareExport } from '@/composables/chat/useChatShareExport'
import type { ShareExportTheme } from '@/composables/chat/useChatShareExport'
import { useMediaQuery } from '@/composables/chat/useMediaQuery'
import {
  fmtTok,
  useChatRenderedMessages,
} from '@/composables/chat/useChatRenderedMessages'
import { useChatRouterDecisionRuntime } from '@/composables/chat/useChatRouterDecisionRuntime'
import { useChatAnswerReveal } from '@/composables/chat/useChatAnswerReveal'
import { useChatRpcEventHandlers } from '@/composables/chat/useChatRpcEventHandlers'
import { useWorkspacePreviewOpening } from '@/composables/chat/useWorkspacePreviewOpening'
import { useChatRpcSubscriptions } from '@/composables/chat/useChatRpcSubscriptions'
import { useChatSend, type ChatSendOutcome } from '@/composables/chat/useChatSend'
import { useChatSteerDelivery } from '@/composables/chat/useChatSteerDelivery'
import { chatTaskId, useChatTaskOwnership } from '@/composables/chat/useChatTaskOwnership'
import {
  allowedComposerRunModes,
  composerRunModeSelectionAction,
  effectiveComposerRunMode,
} from '@/composables/chat/composerRunMode'
import { useSandboxReadinessRefresh } from '@/composables/chat/useSandboxReadinessRefresh'
import { useSandboxSetupRecovery } from '@/composables/chat/useSandboxSetupRecovery'
import { useChatStallWatchdog } from '@/composables/chat/useChatStallWatchdog'
import { useChatTurnAnnouncement } from '@/composables/chat/useChatTurnAnnouncement'
import { useArtifactImageLightbox, type AttachmentImagePreviewSource } from '@/composables/chat/useArtifactImageLightbox'
import { useChatPlans } from '@/composables/chat/useChatPlans'
import { PLAN_CENTER_KEY, type PlanCenter } from '@/modules/planCenter'
import { runStatusLabelText as sessionRunStatusLabelText } from '@/composables/useSessions'
import {
  shouldCanonicalizeInitialDraftRoute,
  type ScopedDraftHistoryState,
  useChatSessionRoute,
} from '@/composables/chat/useChatSessionRoute'
import {
  useChatRunModePreference,
} from '@/composables/chat/useChatRunModePreference'
 import {
   useChatSessionBootstrap,
   type SessionBootstrapRun,
 } from '@/composables/chat/useChatSessionBootstrap'
 import {
   autoSendDraftIsUnchanged,
   sessionRecoverySucceeded,
 } from '@/composables/chat/sessionBootstrapContract'
import {
  acquireSessionBootstrapAdmission,
  claimSessionBootstrapAdmission,
  registerSessionBootstrapAdmissionOwner,
  optionalSessionRpcAllowed,
  optionalSessionReadOptions,
} from '@/composables/chat/sessionBootstrapAdmission'
import { useChatSessionRuntime } from '@/composables/chat/useChatSessionRuntime'
import { useChatSessionViewCache } from '@/composables/chat/useChatSessionViewCache'
import { projectInitialCompactionRows } from '@/utils/chat/compactionPresentation'
import {
  useChatSessionSubscription,
} from '@/composables/chat/useChatSessionSubscription'
import {
  createConversationSessionRuntime,
} from '@/modules/conversationSessionRuntime'
import {
  SESSION_READ_LIFECYCLE_FACTORY_KEY,
  SessionReadFailure,
  type SessionReadMetadata,
  type SessionReadPortLease,
  type SessionReadSnapshot,
} from '@/modules/sessionReadLifecycle'
import {
  CONVERSATION_EVENTS_KEY,
  conversationEventSessionKey,
  type ConversationEvent,
} from '@/modules/conversationEvents'
import {
  useChatSlashCommands,
} from '@/composables/chat/useChatSlashCommands'
import { useChatStream } from '@/composables/chat/useChatStream'
import { useChatToolDisclosureScope } from '@/composables/chat/useChatToolDisclosureScope'
import { useComposerFloatingPreference } from '@/composables/useComposerFloatingPreference'
import { useChatTextRendering } from '@/composables/chat/useChatTextRendering'
import { useChatUsageWidget } from '@/composables/chat/useChatUsageWidget'
import { useChatSessionModel } from '@/composables/chat/useChatSessionModel'
import { useSessionArtifacts } from '@/composables/chat/useSessionArtifacts'
import { useVoiceInput } from '@/composables/chat/useVoiceInput'
import { AUDIO_TRANSCRIPTION_KEY } from '@/modules/audioTranscription'
import { useDocumentEvent } from '@/composables/useDocumentEvent'
import { hasOpenDialogLayer } from '@/composables/useDialogA11y'
import { useToasts } from '@/composables/useToasts'
import { useConfirm } from '@/composables/useConfirm'
import {
  useProjectWorkspaces,
  type ProjectWorkspaceItem,
} from '@/composables/useProjectWorkspaces'
import {
  createDraftProjectHydrationGuard,
  applySessionProjectWorkspaceMetadata,
  useActiveProjectWorkspace,
  type ActiveProjectWorkspaceSnapshot,
} from '@/composables/useActiveProjectWorkspace'
import { useFreshTaskDraft } from '@/composables/useFreshTaskDraft'
import type {
  Attachment,
  ChatMaintenanceEvent,
  ChatMessage,
  ChatPendingItem,
  ChatRenderedMessage,
  ChatRunStatus,
  ChatRunStatusSource,
  ChatRunStatusState,
  ChatSteerCapability,
  ChatStreamTimelineItem,
  ChatToolCall,
  DisplayAttachment,
  ToolResultContext,
} from '@/types/chat'
import {
  createForkTransitionLifetime,
  forkNavigationPhase,
  forkRouteHandoffAction,
  snapshotForkPreviewMessages,
} from '@/utils/chat/forkTransition'
import {
  steerUnavailableReason,
  type SteerUnavailableReason,
} from '@/utils/chat/steerAvailability'
import type { ArtifactPayload } from '@/types/artifacts'
import type { ModelRoutingMode } from '@/types/modelRouting'
import {
  isRecognizedSandboxRunMode,
  normalizeSandboxRunMode,
  type SandboxRunMode,
} from '@/types/sandbox'
import type { ChatPart, InterruptViewState } from '@/types/parts'
import type { ReasoningBlock } from '@/types/turnlog'
import type {
  PromptCacheKeepaliveStatus,
  PromptCacheKeepaliveStatusUpdate,
} from '@/types/promptCacheKeepalive'
import { promptAnnotationAllowed, type PromptAnnotationSnapshot } from '@/types/promptAnnotations'
import type { WorkbenchResource } from '@/types/workbenchResources'
import {
  createWorkbenchResourceRef,
  workbenchResourceRefId,
} from '@/types/workbenchResources'
import type {
  CollaborationMode,
  PlanCardAction,
  PlanCardActionTarget,
  PlanRunSnapshot,
} from '@/types/plans'
import {
  artifactCategory,
  isInlineMediaArtifact,
  isOfficeArtifact,
} from '@/utils/chat/artifacts'
import {
  artifactFromWorkbenchItem,
  fixedArtifactTarget,
  createArtifactPreviewWorkbenchItem,
  requestInitialSectionForWorkbenchItem,
} from '@/workbench/artifactItems'
import { artifactPayloadFromRevision } from '@/workbench/artifactDocumentProvider'
import { prepareCurrentDocumentPreview, resolveCurrentDocumentResource } from '@/workbench/currentDocumentOpening'
import { useArtifactDocumentsStore } from '@/stores/artifactDocuments'
import {
  artifactPayloadFromWorkbenchResource,
  canonicalWorkbenchResources,
  createResourceCollectionWorkbenchItem,
  resourceFromPreparedPreview,
  workbenchResourceKey,
} from '@/workbench/workbenchResourceItems'
import {
  workbenchResourceActionReasonCode,
  workbenchResourceUnavailableReasonKey,
} from '@/workbench/resourceCapabilityPresentation'
import {
  artifactUsesWorkbenchPreview,
  artifactWorkbenchPreviewKind,
  isOfficePreviewFormat,
} from '@/utils/workbench/artifactPreview'
import { findArtifactCard, focusArtifactInTranscript } from '@/utils/chat/artifactFocus'
import {
  classifyArtifactProductError,
} from '@/utils/artifactProductErrors'

import { createHistoryNavigationScrollLock } from '@/utils/chat/historyNavigationScrollLock'
import {
  clearProgrammaticScroll,
  consumeProgrammaticScroll,
} from '@/utils/chat/scrollMutation'
import {
  captureElementScrollAnchor,
  captureVisibleTextScrollAnchor,
  createScrollHandoffGuard,
  restoreElementScrollAnchor,
  restoreTextScrollAnchor,
} from '@/utils/chat/scrollAnchor'
import { readDistanceFromEnd } from '@/utils/virtualizerLayout'
import {
  createComposerRetractionController,
  type ComposerScrollIntent,
} from '@/utils/chat/composerRetraction'
import {
  FINISHED_STREAM_TASK_ID,
  PENDING_STREAM_TASK_ID,
  STOPPED_STREAM_TASK_ID,
} from '@/utils/chat/streamEvents'
import { copyTextWithFallback, copyImageToClipboard, downloadBlob, shareCopyImageSupported } from '@/utils/browser'
import { recordSessionNavigationDiag } from '@/utils/chat/sessionNavigationDiag'
import { currentSessionLink } from '@/utils/chat/sessionLinks'
import {
  toolCallGroups,
  toolGroupStatusText,
  toolSecondaryText,
  toolStatusText,
} from '@/utils/chat/toolDisplay'
import {
  collectClipboardFiles,
  collectClipboardText,
  hasModelInputImageAttachment,
  isLongPlainTextPaste,
  normalizeDisplayAttachment,
  pastedTextAttachmentName,
  isSendableAttachment,
  shouldCaptureFilePaste,
} from '@/utils/chat/attachments'
import { chatMessageKey, isShareableChatMessage } from '@/utils/chat/messageIdentity'
import {
  projectSessionCreationRouterPresentation,
} from '@/utils/chat/sessionCreationRouterPresentation'
import { createPendingInputWal, type PendingInputWal } from '@/utils/chat/pendingInputWal'
import { createPendingQueuePolicy } from '@/utils/chat/pendingQueuePolicy'
import type { AttachmentDraftStore } from '@/utils/chat/attachmentDrafts'
import { agentIdFromSessionKey } from '@/utils/chat/sessionKeys'
import { localizedChatErrorMessage } from '@/utils/chat/errors'
import {
  currentSandboxResumeTurnId,
  isCurrentSandboxResume,
  sandboxResumeMessageTurnId,
  type SandboxResumeIdentity,
} from '@/utils/chat/sandboxResumeGuard'
import { shouldDisableLandingSuggestions } from '@/utils/chat/landingSuggestions'
import {
  handoffPlanQuestionnaireTouch,
  handoffPlanQuestionnaireWheel,
} from '@/utils/chat/planQuestionnaireWheel'
import {
  getChatWheelDirection,
  resolveChatWheelOwnership,
} from '@/utils/chat/chatScrollOwnership'
import { activateAssistantActivitySession, releaseAssistantActivitySession, assistantActivityContinuityKey, clearAssistantActivityExpansionState } from '@/utils/chat/activityDisclosureState'
import { LOCAL_SESSIONS_DELETED_EVENT, localSessionsDeletedDetail } from '@/utils/sessionSync'
import { parseSideChatCommand, useSideChatLauncher, type SideChatLaunchRequest } from '@/modules/sideChatLauncher'
import { useSideChatCommand } from '@/composables/chat/useSideChatCommand'
import { stripBackgroundProcessNoticeTimeline } from '@/utils/chat/backgroundProcessNotice'
import {
  resolveChatHistoryRecoveryState,
  shouldShowConfirmedEmptySession,
  visibleChatHistoryRecoveryState,
} from '@/utils/chat/sessionLoadState'
import {
  canMergeAssistantActivityOrder,
  isSemanticActivityStatusStep,
  projectAssistantActivityTimeline,
  providerActivityLabel,
  splitLiveAssistantTimeline,
} from '@/utils/chat/assistantActivity'

/* ── Types ─────────────────────────────────────────────────────────── */

interface ChatComposerHandle {
  composerElement: () => HTMLElement | null
  canCollapse: () => boolean
  focusTextarea: (options?: { preserveFocus?: boolean }) => void
  isTextareaFocused: () => boolean
  resizeTextarea: () => void
  showSendBlockedHint: () => void
  editorElement: () => HTMLElement | null
  getSelection: () => { start: number; end: number; length: number }
  setSelectionRange: (start: number, end: number) => void
}

type Message = ChatMessage

// Both route chat and a workbench child mount this exact implementation. Host
// differences concern identity/lifetime only, never event folding or rendering.
const props = withDefaults(defineProps<{
  embedded?: boolean
  surfaceVisible?: boolean
  sessionKeyOverride?: string
  policy?: Readonly<ConversationPolicy>
  workbenchOwnerSessionKey?: string
  prepareSession?: () => Promise<string>
  ownerBlocked?: boolean
  pendingInputWal?: PendingInputWal
  pendingQueuePolicy?: ReturnType<typeof createPendingQueuePolicy>
  draftStorage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>
  attachmentDraftStore?: AttachmentDraftStore
  draftIdentity?: string
  inheritedRunMode?: string | null
  expectedWorkspaceId?: string | null
}>(), { surfaceVisible: true })
const conversationPolicy = computed(() => props.policy ?? MAIN_CONVERSATION_POLICY)
const surfaceVisible = computed(() => props.surfaceVisible !== false)
const workbenchOwnerKey = computed(() => props.workbenchOwnerSessionKey || sessionKey.value)
const preparingHostSession = ref(false)
const workspaceBindingMismatch = ref(false)
const activityOwner = Symbol('conversation-view')

/* ── Constants ─────────────────────────────────────────────────────── */

const CHAT_RUN_STATUS_VALUES: ChatRunStatusState[] = [
  'queued',
  'running',
  'approval_pending',
  'interrupted',
  'failed',
  'timeout',
  'cancelled',
]

const toolResultModal = ref<{
  open: boolean
  title: string
  content: string
  context?: ToolResultContext
}>({ open: false, title: '', content: '' })

/* ── Stores / Router ───────────────────────────────────────────────── */

const injectedGatewayAccess = inject(GATEWAY_ACCESS_KEY)
if (!injectedGatewayAccess) throw new Error('GatewayAccess was not provided')
const gatewayAccess = injectedGatewayAccess
// Q1 select-to-activate: the composer "choose expert" entry is offered only when
// the existing market.search RPC is available and this is a routed (non-embedded)
// chat surface. No new RPC method or HTTP endpoint is introduced.
const marketCatalog = inject(MARKET_CATALOG_KEY, null)
const canChooseExpert = computed(() => Boolean(marketCatalog?.supports('market.search')) && !props.embedded)
const expertPickerOpen = ref(false)
// The composer affordance the picker popover anchors to (the landing chooser or
// the mounted-expert chip); null only when opened without a trigger element.
const expertPickerAnchor = ref<HTMLElement | null>(null)
const deliveryIdentity = computed(() => gatewayAccess.deliveryIdentity)
const gatewayConnectionState = computed(() => {
  if (gatewayAccess.availability === 'available') {
    const phase = gatewayAccess.connectionPhase
      || (gatewayAccess.isResuming || gatewayAccess.connectionHealth === 'suspect' ? 'suspect' : 'healthy')
    return phase === 'healthy' ? 'connected' : 'connecting'
  }
  return gatewayAccess.availability === 'preparing' ? 'connecting' : 'disconnected'
})
const pendingInputQueue = inject(PENDING_INPUT_QUEUE_KEY, null)
const sessionRouting = inject(SESSION_ROUTING_KEY) as SessionRouting | undefined
if (!sessionRouting) throw new Error('SessionRouting was not provided')
const injectedSessionDirectory = inject(SESSION_DIRECTORY_KEY)
if (!injectedSessionDirectory) throw new Error('SessionDirectory was not provided')
const sessionDirectory = injectedSessionDirectory
const injectedSessionLifecycle = inject(SESSION_LIFECYCLE_KEY)
if (!injectedSessionLifecycle) throw new Error('SessionLifecycle was not provided')
const sessionLifecycle = injectedSessionLifecycle
const injectedTurnCommands = inject(TURN_COMMANDS_KEY)
if (!injectedTurnCommands) throw new Error('TurnCommands was not provided')
const turnCommands: TurnCommands = injectedTurnCommands
const injectedDurableDelivery = inject(DURABLE_DELIVERY_KEY)
if (!injectedDurableDelivery) throw new Error('DurableDelivery was not provided')
const durableDelivery = injectedDurableDelivery
const injectedApprovalCenter = inject(APPROVAL_CENTER_KEY)
if (!injectedApprovalCenter) throw new Error('ApprovalCenter was not provided')
const approvalCenter: ApprovalCenter = injectedApprovalCenter
const injectedGoalCenter = inject(GOAL_CENTER_KEY)
if (!injectedGoalCenter) throw new Error('GoalCenter was not provided')
const goalCenter: GoalCenter = injectedGoalCenter
const injectedPlanCenter = inject(PLAN_CENTER_KEY)
if (!injectedPlanCenter) throw new Error('PlanCenter was not provided')
const planCenter: PlanCenter = injectedPlanCenter
const injectedGoalContinuity = inject(GOAL_CONTINUITY_KEY)
if (!injectedGoalContinuity) throw new Error('GoalContinuity was not provided')
const goalContinuity: GoalContinuity = injectedGoalContinuity
const injectedAppSettings = inject(APP_SETTINGS_KEY)
if (!injectedAppSettings) throw new Error('AppSettings was not provided')
const injectedUsageReporting = inject(USAGE_REPORTING_KEY)
if (!injectedUsageReporting) throw new Error('UsageReporting was not provided')
const usageReporting: UsageReporting = injectedUsageReporting
const injectedCommandCatalog = inject(COMMAND_CATALOG_KEY)
if (!injectedCommandCatalog) throw new Error('CommandCatalog was not provided')
const commandCatalog: CommandCatalog = injectedCommandCatalog
const skillCatalog = inject(SKILL_CATALOG_KEY, undefined)
const injectedPromptCacheLease = inject(PROMPT_CACHE_LEASE_KEY)
if (!injectedPromptCacheLease) throw new Error('PromptCacheLease was not provided')
const promptCacheLease: PromptCacheLease = injectedPromptCacheLease
const injectedClarificationSubmission = inject(CLARIFICATION_SUBMISSION_KEY)
if (!injectedClarificationSubmission) {
  throw new Error('ClarificationSubmission was not provided')
}
const clarificationSubmission: ClarificationSubmission = injectedClarificationSubmission
const injectedSessionMaintenance = inject(SESSION_MAINTENANCE_KEY)
if (!injectedSessionMaintenance) throw new Error('SessionMaintenance was not provided')
const sessionMaintenance: SessionMaintenance = injectedSessionMaintenance
const conversationEvents = inject(CONVERSATION_EVENTS_KEY)
if (!conversationEvents) throw new Error('ConversationEvents was not provided')
const sessionReadLifecycleFactory = inject(SESSION_READ_LIFECYCLE_FACTORY_KEY)
if (!sessionReadLifecycleFactory) throw new Error('SessionReadLifecycleFactory was not provided')
const injectedProviderConfiguration = inject(PROVIDER_CONFIGURATION_KEY)
const injectedSandboxRuntime = inject(SANDBOX_RUNTIME_KEY)
if (!injectedSandboxRuntime) throw new Error('SandboxRuntime was not provided')
const sandboxRuntime: SandboxChatRuntime = injectedSandboxRuntime
const injectedAudioTranscription = inject(AUDIO_TRANSCRIPTION_KEY)
if (!injectedAudioTranscription) throw new Error('AudioTranscription was not provided')
if (!injectedProviderConfiguration) throw new Error('ProviderConfiguration was not provided')
const injectedSetupWorkflow = inject(SETUP_WORKFLOW_KEY)
if (!injectedSetupWorkflow) throw new Error('SetupWorkflow was not provided')
const injectedArtifactWorkbench = inject(ARTIFACT_WORKBENCH_KEY)
if (!injectedArtifactWorkbench) throw new Error('ArtifactWorkbench was not provided')
const artifactWorkbench = injectedArtifactWorkbench
if (!injectedArtifactWorkbench) throw new Error('ArtifactWorkbench was not provided')

async function resolveCreatedSessionAvailability(sessionKey: string): Promise<boolean> {
  try {
    await sessionDirectory.resolve({ key: sessionKey })
    return true
  } catch (error: unknown) {
    if (error instanceof SessionDirectoryError && error.code === 'not-found') return false
    throw error
  }
}
const sandboxSetupStore = useSandboxSetupStore()
const {
  ensuring: sandboxSetupPending,
  outcome: sandboxSetupOutcome,
} = storeToRefs(sandboxSetupStore)
// Setup runs before this view's/ancestor children's mounted hooks. Holding the
// admission gate here prevents global onboarding/workspace metadata calls from
// entering the serialized Gateway queue ahead of session recovery.
let releaseOptionalRpcAdmission: (() => void) | null =
  claimSessionBootstrapAdmission()
const unregisterSessionBootstrapOwner = registerSessionBootstrapAdmissionOwner()
onScopeDispose(() => {
  unregisterSessionBootstrapOwner()
  releaseOptionalRpcAdmission?.()
  releaseOptionalRpcAdmission = null
})
let optionalRpcAdmissionGeneration = 0
const appStore = useAppStore()
const workbenchStore = useWorkbenchStore()

function openWorkbenchItemExplicit(item: Parameters<typeof workbenchStore.openItem>[0]): boolean {
  const opened = workbenchStore.openItem(item)
  // Late resource reads can register on a background owner's shelf. They must
  // not reveal an unrelated foreground tab on a constrained screen.
  if (opened && workbenchStore.activeItemId === item.id) workbenchStore.requestReveal()
  return opened
}

function artifactPreviewItemForExplicitOpen(
  options: Parameters<typeof createArtifactPreviewWorkbenchItem>[0],
) {
  const item = createArtifactPreviewWorkbenchItem(options)
  if (props.workbenchOwnerSessionKey) item.scope = { type: 'session', id: props.workbenchOwnerSessionKey }
  return requestInitialSectionForWorkbenchItem(
    item,
    workbenchStore.items.find(candidate => candidate.id === item.id) || null,
  )
}

const artifactPromptAnnotationsStore = useArtifactPromptAnnotationsStore()
const workbenchResourcesStore = useWorkbenchResourcesStore()
const artifactDocumentsStore = useArtifactDocumentsStore()
const artifactImageLightbox = useArtifactImageLightbox()
const platform = usePlatform()
const router = useRouter()
const { t, locale } = useI18n()
const { pushToast } = useToasts()
const { confirm } = useConfirm()
const projectWorkspaces = useProjectWorkspaces()
const activeProjectWorkspace = useActiveProjectWorkspace()
watch(() => gatewayAccess.deliveryIdentity && gatewayAccess.canManageProjectWorkspaces ? JSON.stringify([
  gatewayAccess.deliveryIdentity, gatewayAccess.loadConnectionEndpoint(), gatewayAccess.subscriptionEpoch,
]) : null, scope => activeProjectWorkspace.setPresentationScope(scope), { immediate: true, flush: 'sync' })
watch(projectWorkspaces.validationGeneration,
  () => activeProjectWorkspace.invalidatePhysicalSnapshots(), { flush: 'sync' })
let workbenchMetadataScope: string | null = null
let workbenchIdentityRevision = 0
const draftProjectHydration = createDraftProjectHydrationGuard()
const {
  pendingWorkspaceId,
  boundWorkspaceId,
  activeWorkspace,
  status: activeWorkspaceStatus,
  presentationStatus: activeWorkspacePresentationStatus,
  sendBlockedReason: activeWorkspaceSendBlockedReason,
} = activeProjectWorkspace
const projectPickerOpen = ref(false)
const projectBindingBusy = ref(false)
interface DraftProjectChoice {
  sessionKey: string
  agentId: string
  projectId: string
  connectionEpoch: number
  target?: ActiveProjectWorkspaceSnapshot | null
}
let draftProjectChoice: DraftProjectChoice | null = null
let activeProjectValidationController: AbortController | null = null

function cancelActiveProjectValidation() {
  activeProjectValidationController?.abort()
  activeProjectValidationController = null
}

const isCompactViewport = useMediaQuery('(max-width: 480px)')
const isDesktopViewport = useMediaQuery('(min-width: 769px)')
const landingAgentId = computed(() => agentIdFromSessionKey(sessionKey.value))
// True when the current draft opened with prefilled composer text (Sessions
// Hub task input); the landing suggestion chips stay out of the way then.
const landingPrefilled = ref(false)
// Holds the prefill text when the Sessions Hub hand-off requested a one-step
// send ("Start task"). Flushed in onMounted once the draft subscription is live
// so the first turn streams into this view. Empty string = nothing pending.
const pendingAutoSend = ref('')
const pendingAutoSendSessionKey = ref('')

/* ── DOM refs ──────────────────────────────────────────────────────── */

const chatRootRef = ref<HTMLElement | null>(null)
const threadRef = ref<HTMLElement | null>(null)
const threadHeaderRef = ref<HTMLElement | null>(null)
const goalRunDockRef = ref<HTMLElement | null>(null)
const messageListRef = ref<ChatMessageListVirtualizer | null>(null)
function threadDistanceFromEnd(container = threadRef.value): number {
  return container && container === threadRef.value && messageListRef.value
    ? messageListRef.value.getDistanceFromEnd()
    : readDistanceFromEnd(container)
}
const conversationMinimapRef = ref<{ cancelNavigation: () => void } | null>(null)
const bottomSentinelRef = ref<HTMLElement | null>(null)
const jumpToLatestButtonRef = ref<HTMLButtonElement | null>(null)
const slashMenuRef = ref<HTMLElement | null>(null)
let bottomIntersectionObserver: IntersectionObserver | null = null
const composerRef = ref<ChatComposerHandle | null>(null)
/* Floating-composer retract: a pure controller accumulates slow user travel
   while ignoring scrollTop changes caused by history, minimap, and layout. */
const composerRetraction = createComposerRetractionController()
const composerCollapsed = ref(false)
let pendingComposerScrollIntent: ComposerScrollIntent = null
let composerScrollIntentTimer: number | null = null

// Settings → Appearance "Floating composer" toggle. Off: the composer docks in
// the normal layout and never retracts; on (default): it floats over the
// transcript and collapses to a single line while scrolling up.
const { enabled: composerFxEnabled } = useComposerFloatingPreference()
/* ── State ─────────────────────────────────────────────────────────── */

const sessionKey = ref('')
const optimisticSessionTitle = ref<{ key: string; title: string } | null>(null)
const draftHandoffSourceKey = ref<string | null>(null)
function clearPendingComposerScrollIntent() {
  pendingComposerScrollIntent = null
  if (composerScrollIntentTimer !== null) {
    window.clearTimeout(composerScrollIntentTimer)
    composerScrollIntentTimer = null
  }
}

function resetComposerRetraction() {
  clearPendingComposerScrollIntent()
  composerCollapsed.value = composerRetraction.reset()
}

function expandComposer() {
  clearPendingComposerScrollIntent()
  composerCollapsed.value = composerRetraction.expand(threadRef.value?.scrollTop ?? null)
}

function markThreadScrollIntent(intent: Exclude<ComposerScrollIntent, null>) {
  pendingComposerScrollIntent = intent
  if (composerScrollIntentTimer !== null) window.clearTimeout(composerScrollIntentTimer)
  // Wheel scrolling can land one frame after its input event. A short token
  // covers that browser scheduling gap; direction matching still rejects a
  // history-prepend correction that moves opposite to the gesture.
  composerScrollIntentTimer = window.setTimeout(() => {
    pendingComposerScrollIntent = null
    composerScrollIntentTimer = null
  }, 120)
}

function currentThreadScrollIntent(): ComposerScrollIntent {
  return pendingComposerScrollIntent
}

watch(composerFxEnabled, resetComposerRetraction, { flush: 'sync' })
watch(sessionKey, resetComposerRetraction, { flush: 'sync' })
const promptAnnotationsEnabled = computed(() => (
  appStore.features.artifactPromptAnnotations === true
))
const officePromptAnnotationsEnabled = computed(() => (
  appStore.features.officePromptAnnotations === true
))
function annotationAllowed(annotation: Pick<PromptAnnotationSnapshot, 'selection'> | undefined) {
  return promptAnnotationAllowed(annotation, {
    native: promptAnnotationsEnabled.value,
    office: officePromptAnnotationsEnabled.value,
  })
}
const workbenchResourcesEnabled = computed(() => (
  appStore.features.documentWorkbenchResources === true
  || promptAnnotationsEnabled.value
  || officePromptAnnotationsEnabled.value
))
const attachmentWorkbenchPreviewEnabled = computed(() => (
  workbenchEnabled.value
  && workbenchResourcesEnabled.value
  && artifactWorkbench.resources.available()
))
const attachmentWorkbenchEditEnabled = computed(() => (
  attachmentWorkbenchPreviewEnabled.value
  && artifactWorkbench.resources.canImportDocuments()
))
const activePromptAnnotations = computed(() =>
  artifactPromptAnnotationsStore.activeDraftsForSession(sessionKey.value, annotationAllowed))
const sendableAnnotationDraftIds = computed(() =>
  artifactPromptAnnotationsStore.sendableDraftsForSession(sessionKey.value, annotationAllowed)
    .map(annotation => annotation.annotationId))

function promptAnnotationBlockedMessage(): string {
  if (!promptAnnotationsEnabled.value && !officePromptAnnotationsEnabled.value) return ''
  const reason = artifactPromptAnnotationsStore.sendBlockedReason(sessionKey.value, annotationAllowed)
  if (reason === 'stale') return t('workbench.annotationUnified.stale')
  if (reason === 'editing') return t('chat.promptAnnotations.editingBlocked')
  if (reason === 'too-long') return t('chat.promptAnnotations.tooLongBlocked')
  return ''
}

async function updatePromptAnnotation(annotationId: string, body: string) {
  if (!annotationAllowed(artifactPromptAnnotationsStore.annotations[annotationId])) return
  try {
    await artifactPromptAnnotationsStore.update(annotationId, body)
  } catch {
    pushToast(t('chat.promptAnnotations.updateFailed'), { tone: 'danger' })
  }
}

async function discardPromptAnnotation(annotationId: string) {
  try {
    await artifactPromptAnnotationsStore.discard(annotationId)
  } catch {
    pushToast(t('chat.promptAnnotations.discardFailed'), { tone: 'danger' })
  }
}

async function jumpPromptAnnotation(annotationId: string) {
  const annotation = artifactPromptAnnotationsStore.annotations[annotationId]
  if (!annotation || !annotationAllowed(annotation)) return
  const activated = await focusArtifactPromptAnnotation({
    annotationId,
    documentId: annotation.documentId,
    sessionKey: annotation.sessionKey,
  })
  if (!activated) {
    pushToast(t('chat.promptAnnotations.focusUnavailable'), { tone: 'warn' })
    return
  }

}

async function reusePromptAnnotation(annotation: PromptAnnotationSnapshot) {
  if (
    !promptAnnotationsEnabled.value
    || annotation.selection !== undefined
    || !annotation.body.trim()
    || !sessionKey.value
    || !workbenchEnabled.value
  ) return
  const activated = await reuseArtifactPromptAnnotation({
    body: annotation.body,
    documentId: annotation.documentId,
    sessionKey: sessionKey.value,
  })
  if (!activated) {
    pushToast(t('chat.promptAnnotations.reuseUnavailable'), { tone: 'warn' })
  }
}
const promptCacheKeepaliveOpen = ref(false)
const promptCacheKeepaliveStatus = ref<PromptCacheKeepaliveStatus | null>(null)
const promptCacheKeepaliveAvailable = computed(() => (
  promptCacheLease.isAvailable()
))
const workbenchEnabled = computed(() => appStore.features.artifactWorkbench === true)
const browserUseSupported = computed(() => workbenchEnabled.value && !shareMode.value
  && platform.capabilities.hasNativeWorkbenchSurfaces === true
  && Boolean(platform.workbench.native)
  && gatewayConnectionState.value === 'connected'
  && Boolean(skillCatalog?.supportsCandidates()))
let browserUseSelectionSequence = 0
const browserUseSelection = ref<{ sessionKey: string; requestId: number } | null>(null)
const browserUseSelectionPending = computed(() => browserUseSelection.value?.sessionKey === sessionKey.value)

const promptAnnotationDesktopAvailable = computed(() => (
  workbenchEnabled.value
  && promptAnnotationsEnabled.value
  && platform.id === 'desktop'
  && platform.capabilities.hasNativeWorkbenchSurfaces === true
))
const { inputText, composerText, localPaths, appendLocalPaths, removeLocalPath, restoreInput } = useLocalPathDraft()
const selectedSkills = ref<SelectedSkillRef[]>([])
const skillPositions = ref<Record<string, number>>({})
const slashPaletteId = `chat-slash-options-${useId()}`
const composerRevision = ref(0)
const aborted = ref(false)
const autoScroll = ref(true)
const findOwnsViewport = ref(false)
// Every session gets a monotonically increasing scroll epoch. Any queued
// layout/render callback from an older epoch must become a no-op; the DOM node
// for the thread is intentionally reused so focus and native scrolling remain
// stable during route changes.
const scrollEpoch = ref(0)
let sessionScrollSwitching = false
let sessionScrollInputEpoch: number | null = null
let initialSessionPinFrame: number | null = null
let sessionScrollBaseline: {
  top: number
  height: number
  clientHeight: number
} | null = null
const historyNavigationScrollLock = createHistoryNavigationScrollLock(autoScroll)
const LIVE_EDGE_EPSILON_PX = 2
const SCROLL_DIRECTION_EPSILON_PX = 0.5
let lastObservedThreadScrollTop: number | null = null
let readerMovingAway = false
let scrollDiagnosticFrame = 0

let activeTouchIdentifier: number | null = null
let touchStartX = 0
let touchStartY = 0
let questionnaireTouch: { identifier: number, x: number, y: number } | null = null
let activePointerId: number | null = null
let pointerStartX = 0
let pointerStartY = 0
// Native scrollbar drags and middle-button auto-scroll may emit scroll events
// without a wheel/touch/keyboard event on the thread. Keep a short-lived
// pointer marker so those source-less moves can interrupt explicit navigation
// without mistaking smooth-scroll frames for reader input.
let sourceLessScrollPointerId: number | null = null
let activeHistoryNavigationEpoch: number | null = null
let activeHistoryNavigationSessionKey = ''
let activeThreadNavigationCancel: (() => void) | null = null
let activeThreadNavigationTimer: number | null = null

function resetReaderScrollTracking() {
  lastObservedThreadScrollTop = null
  readerMovingAway = false
}

function recordChatScrollDiagnostic(
  source: string,
  writer: string,
  container: HTMLElement,
  beforeScrollTop: number | null,
) {
  if (!import.meta.env.DEV || typeof console === 'undefined') return
  const afterScrollTop = container.scrollTop
  if (beforeScrollTop === afterScrollTop && source !== 'programmatic') return
  console.debug('[chat-scroll]', {
    epoch: scrollEpoch.value,
    sessionKey: sessionKey.value,
    source,
    writer,
    beforeScrollTop,
    afterScrollTop,
    bottomGap: threadDistanceFromEnd(container),
    frame: ++scrollDiagnosticFrame,
  })
}

watch(autoScroll, following => {
  if (following) readerMovingAway = false
}, { flush: 'sync' })
const composing = ref(false)
const messages = ref<Message[]>([])

type ForkTransitionPhase = 'creating' | 'opening' | 'returning' | 'error'

interface ForkTransitionState {
  generation: number
  parentKey: string
  childKey: string
  targetKey: string
  throughTurnId?: string
  phase: ForkTransitionPhase
  errorReason?: 'navigation' | 'history' | 'live'
  /** Render-only snapshot; never becomes the child session's canonical messages. */
  previewMessages: ChatRenderedMessage[]
}

const forkTransition = ref<ForkTransitionState | null>(null)
const forkInFlight = computed(() => (
  forkTransition.value !== null && forkTransition.value.phase !== 'error'
))
const forkTransitionLifetime = createForkTransitionLifetime()

// Session / UI
const lastHeaderRole = ref('')
const lastHeaderDay = ref('')
const threadDragOver = ref(false)
const threadDragDepth = ref(0)
const shareMode = ref(false)
const shareSaving = ref(false)
const selectedShareMessageIds = ref<Set<string>>(new Set())
const shareBannerRef = ref<HTMLElement | null>(null)
// Preview-before-download: Save renders the PNG to a blob and opens the modal
// instead of downloading blind. The view owns the object-URL lifecycle.
const sharePreview = ref<{ url: string; blob: Blob; filename: string } | null>(null)
const shareTheme = ref<ShareExportTheme>('light')
// Whether the browser can copy an image to the clipboard. Resolved once: the
// capability does not change within a session, and the modal hides Copy when false.
const copySupported = shareCopyImageSupported()

const chatElevatedMode = useChatElevatedMode({
  sessionKey,
  connectionState: gatewayConnectionState,
  approvalCenter,
})
// Persist the composer draft per session so a refresh / session switch / crash
// before the backend accepts a send cannot silently lose typed text (issue 248).
// An embedded owner exists before its first wire session. Keep that owner's
// draft stable across lazy session creation and tab reader remounts.
const draftSessionKey = props.draftIdentity ? ref(props.draftIdentity) : sessionKey
const draftPersistence = useChatDraftPersistence({ sessionKey: draftSessionKey, inputText: composerText, localPaths, selectedSkills, skillPositions,
  ...(props.embedded ? { storage: props.draftStorage ?? createMemoryChatDraftStorage() } : {}),
})
const {
  elevatedMode,
  loadElevatedMode,
  setGlobalElevatedMode,
  normalizeElevatedMode,
} = chatElevatedMode

const {
  runMode: globalRunMode,
  allowedRunModes,
  hydrateRunModePreference,
  setGlobalRunMode,
  applyRunModePreferenceChanged,
} = useChatRunModePreference({
  sandbox: sandboxRuntime,
  runModePolicy: () => gatewayAccess.runModePolicy,
})
async function refreshRunModePreference() {
  try {
    await hydrateRunModePreference()
  } catch (cause) {
    console.warn(
      'Failed to hydrate global sandbox run mode:',
      cause instanceof Error ? cause.message : String(cause),
    )
  }
}
const activeRunModeLock = ref<SandboxRunMode | null>(null)
// A temporary host inherits its parent's execution preference without changing
// the global default used by unrelated chats. Explicit composer choices remain
// local to this instance as well.
const savedRunMode = props.draftStorage?.getItem('conversation.run-mode')
const localRunMode = ref<SandboxRunMode | null>(isRecognizedSandboxRunMode(savedRunMode)
  ? normalizeSandboxRunMode(savedRunMode) : null)
const preferredRunMode = computed<SandboxRunMode>(() => localRunMode.value
  ?? (isRecognizedSandboxRunMode(props.inheritedRunMode)
    ? normalizeSandboxRunMode(props.inheritedRunMode) : globalRunMode.value))
const requestedRunMode = computed<SandboxRunMode>(
  () => activeRunModeLock.value ?? preferredRunMode.value,
)

const sandboxSetupRecovery = useSandboxSetupRecovery({
  sandbox: sandboxRuntime,
  connectionState: gatewayConnectionState,
  runMode: requestedRunMode,
  autoRefresh: false,
})
const sandboxReadinessRefresh = useSandboxReadinessRefresh({
  connectionState: gatewayConnectionState,
  allowed: optionalSessionRpcAllowed,
  recovery: sandboxSetupRecovery,
})
const {
  status: sandboxSetupStatus,
} = sandboxSetupRecovery
const runMode = computed<SandboxRunMode>(() => effectiveComposerRunMode(
  preferredRunMode.value,
  sandboxSetupStatus.value,
  activeRunModeLock.value,
  sandboxSetupRecovery.resolved.value,
))
const composerAllowedRunModes = computed<SandboxRunMode[]>(() => allowedComposerRunModes(
  allowedRunModes.value,
  sandboxSetupStatus.value,
  sandboxSetupRecovery.resolved.value,
  sandboxSetupRecovery.available.value,
))
const composerSafeSetupAvailable = computed(() =>
  !sandboxSetupPending.value && sandboxSetupRecovery.canSetup.value)
const composerSandboxSetupOpen = ref(false)
const sandboxIdentityRepairRequired = computed(() => (
  sandboxSetupStatus.value?.detail?.includes('offline_identity_repair_required') === true
  || sandboxSetupStore.status?.detail?.includes('offline_identity_repair_required') === true
))

async function refreshPostBootstrapMetadata() {
  await refreshRunModePreference()
  if (!chatViewDisposed && gatewayAccess.isAvailable) {
    await sandboxReadinessRefresh.refreshAfterBootstrap()
  }
}

// Run status
const runStatus = ref<ChatRunStatus>({ status: 'idle', label: t('chat.status.idle'), task: null })

// Epoch / seq
const currentEpoch = ref(0)
const lastStreamSeq = ref(0)
// One Conversation owner is shared by the subscription and event adapters.
// Its cursor policy remains projected into legacy refs, while the event source
// and subscription leases stay behind the transport-neutral runtime seam.
const conversationSessionRuntime = createConversationSessionRuntime<
  ConversationEvent,
  SessionReadPortLease
>({
  source: conversationEvents,
  events: {
    sessionKey: conversationEventSessionKey,
    invalidatesSession: event => event.kind === 'conversation' && event.event.semanticKind === 'session-epoch-changed',
  },
})
const conversationRuntime = conversationSessionRuntime.cursor
const sessionReadLifecycle = sessionReadLifecycleFactory.create({
  cursor: conversationRuntime,
  getInstalledCursor: () => conversationRuntime.createCursor(sessionKey.value, {
    sessionEpoch: currentEpoch.value,
    streamGeneration: streamGeneration.value,
    streamSeq: lastStreamSeq.value,
  }),
  subscriptions: conversationSessionRuntime.subscriptions,
  prepareReadRetirement: key => conversationSessionRuntime.events.prepareReadRetirement(key),
})
const activeTaskGroups = ref<Set<string>>(new Set())
// Task id whose output the live stream renders; binds late events to the
// current turn so a prior task can't leak into it (issue 344).
const activeStreamTaskId = ref<string>('')
const activeStreamSessionKey = ref<string>('')
const acceptanceStopPending = ref(false)
const acceptanceRecoveryPending = ref(false)
const acceptanceStopAvailable = ref(false)
const durableStopPending = ref(false)
const taskOwnership = useChatTaskOwnership()
const taskProgress = useChatTaskProgress({
  sessionKey, currentEpoch, activeTaskId: taskOwnership.stopTargetTaskId,
})
const ordinaryTaskProgress = taskProgress.progress
const isStopPending = computed(() => (
  Boolean(taskOwnership.stopRequestedTaskId.value)
  || acceptanceStopPending.value
  || (durableStopPending.value && !acceptanceStopAvailable.value && !taskOwnership.stopTargetTaskId.value)
))
let bindActiveStreamTask = (taskId: string) => { activeStreamTaskId.value = taskId }
let restoreLiveTurnSnapshot = (_snapshot: SessionReadSnapshot) => {}

function projectWorkspaceFromSessionRead(
  value: SessionReadMetadata['projectWorkspace'],
): ActiveProjectWorkspaceSnapshot | null {
  if (!value) return null
  const id = typeof value.id === 'string' ? value.id : ''
  if (!id) return null
  const availabilityReason = typeof value.availabilityReason === 'string'
    ? value.availabilityReason
    : undefined
  return {
    id,
    name: typeof value.name === 'string' ? value.name : '',
    path: typeof value.path === 'string' ? value.path : '',
    available: value.available === true,
    removed: value.removed === true,
    ...(availabilityReason ? { availabilityReason } : {}),
  }
}

// Pending session intent
const pendingSessionIntent = ref<string | null>(null)
const workbenchSessionPreparing = ref(false)
let workbenchMaterializedSessionKey = ''
let workbenchPreparationNavigationEpoch = 0
const pendingForkBeforeMessageId = ref<string | null>(null)
const freshTaskDraft = useFreshTaskDraft()
const promptCacheKeepaliveSessionReady = computed(() => pendingSessionIntent.value === null)

function isProvisionalDraftSession(): boolean {
  return pendingSessionIntent.value === 'new_chat' || Boolean(props.embedded && !sessionKey.value)
}

function isDraftSurface(): boolean {
  return isDraftRoute() || isProvisionalDraftSession()
}

async function refreshPromptCacheKeepaliveStatus() {
  const key = sessionKey.value
  if (
    !key
    || !promptCacheKeepaliveAvailable.value
    || !promptCacheKeepaliveSessionReady.value
  ) return
  try {
    const next = await promptCacheLease.status(key)
    if (sessionKey.value === key) promptCacheKeepaliveStatus.value = next
  } catch {
    // The settings dialog owns actionable RPC errors. Menu refresh is best effort.
  }
}

function onPromptCacheKeepaliveSaved(update: PromptCacheKeepaliveStatusUpdate) {
  if (update.sessionKey === sessionKey.value) {
    promptCacheKeepaliveStatus.value = update.status
  }
}

watch(sessionKey, () => {
  promptCacheKeepaliveStatus.value = null
})

function activeSnapshot(workspace: ProjectWorkspaceItem): ActiveProjectWorkspaceSnapshot {
  return {
    id: workspace.id,
    name: workspace.name,
    path: workspace.path,
    available: workspace.available,
    removed: false,
    ...(workspace.availabilityReason
      ? { availabilityReason: workspace.availabilityReason }
      : {}),
  }
}
let applySessionRunState: (source: ChatRunStatusSource | null | undefined) => void = () => {}
let resetComposerInputHistory: () => void = () => {}

const chatTextRendering = useChatTextRendering()
const {
  renderMarkdown,
  sanitizeCopyText,
  stripDirectiveTags,
  stripGeneratedArtifactMarkers,
  stripTimePrefix,
} = chatTextRendering

// Resolution side-map for inline interrupt parts, owned here so it can be shared
// between the stream (which threads it into the turn-log fold) and the approvals
// composable (its sole writer). Constructed before the stream because the stream
// reads it at build time; the approvals composable, built later, drives it.
const interruptState = ref<ReadonlyMap<string, InterruptViewState>>(new Map())

const chatStream = useChatStream({
  presentationVisible: surfaceVisible,
  messages,
  lastHeaderRole,
  aborted,
  autoScroll,
  runStatus,
  applySessionRunState: source => applySessionRunState(source),
  renderMarkdown,
  stripDirectiveTags,
  stripGeneratedArtifactMarkers,
  scrollToBottom,
  interruptState,
  streamIdleTimeoutMs: () => gatewayAccess.streamIdleTimeoutMs,
  toolStateScope: () => liveToolStateScope.value,
})
const {
  isStreaming,
  streamArtifacts,
  streamBubble,
  streamHasVisibleOutput,
  streamActivityStale,
  streamPhaseElapsed,
  streamTurnElapsed,
  streamToolElapsedText,
  streamIdleTimeoutMs,
  thinkingVisible,
  thinkingText,
  startStreaming,
  reconcileStreamTaskClock,
  resetStreamForRouterReplay,
  resetLiveTurnState: resetStreamLiveTurnState,
  resetStreamIdleTimer,
  setStreamConnectionAvailable,
  setStreamActivity,
  isToolGroupOpen,
  toggleToolGroup,
  isToolItemOpen,
  toggleToolItem,
  migrateToolDisclosureScope,
  cleanup: cleanupStream,
  foldedTurn,
  toolInputPreviews,
  appendInterruptFrame,
} = chatStream
// Register departure capture before session-scoped routing/live reset watchers.
// Only display data is retained; subscription, ownership and approvals recover
// through their existing authoritative readers.
const sessionViewCache = useChatSessionViewCache({
  currentReadAuthority: () => sessionReadLifecycle.current(),
  sessionKey, deliveryIdentity, messages, waitForLive: true,
  capturePresentation: captureSessionPresentation,
  captureViewport: captureSessionViewport,
})
const visualizeDraft = useVisualizeDraft({
  sessionKey, deliveryIdentity, generation: sessionViewCache.generation,
  available: key => visualizeConversationEnabled(key),
})
// Task events can confirm an owner before deferred session metadata arrives.
// Keep that control fact separate from completion of the display snapshot.
const presentationMetadataReady = ref(false)
useBrowserAutomationState({
  native: platform.workbench.native,
  sessionKey,
  connected: computed(() => gatewayAccess.isAvailable
    && gatewayAccess.isAuthenticated && gatewayAccess.isLocalOwner),
  isStreaming,
  runStatus,
  activeStreamTaskId,
  activeStreamSessionKey,
})
watch(
  () => gatewayAccess.isAvailable,
  available => setStreamConnectionAvailable(available),
  { immediate: true },
)
const nativeAttachmentSession = ref<{ key: string; epoch: number } | null>(null)
watch(sessionKey, () => { nativeAttachmentSession.value = null }, { flush: 'sync' })
const attachmentDraftIdentity = ref<string | null>(null)
const attachmentDraftIdentityPending = ref(false)
watch(() => gatewayAccess.deliveryIdentity, async (identity, _previous, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  attachmentDraftIdentity.value = null
  attachmentDraftIdentityPending.value = false
  if (!identity) return
  if (platform.id !== 'desktop') { attachmentDraftIdentity.value = identity; return }
  attachmentDraftIdentityPending.value = true
  try {
    const connection = await platform.gateway.getAttachmentBinding?.()
    if (!current || !gatewayAccess.isLocalOwner || !connection?.profileFingerprint) return
    // A verified owned profile remains the same draft owner across desktop
    // restarts; the per-launch native selection secret never enters IndexedDB.
    attachmentDraftIdentity.value = JSON.stringify(['desktop-profile-v1', connection.profileFingerprint, 'owner'])
  } catch { /* Identity remains unproven until the next connection update. */ }
  finally { if (current) attachmentDraftIdentityPending.value = false }
}, { immediate: true })
const chatAttachments = useChatAttachments(artifactWorkbench.content, {
  draftStore: props.attachmentDraftStore,
  draftOwnerState: () => [inputText.value, selectedSkills.value],
  draftScopePending: () => attachmentDraftIdentityPending.value,
  draftScope: () => attachmentDraftIdentity.value && (props.draftIdentity || sessionKey.value)
    ? { identity: attachmentDraftIdentity.value, sessionKey: props.draftIdentity || sessionKey.value } : null,
  native: platform.files,
  nativeIsCurrent: context => context.sessionKey === sessionKey.value
    && nativeAttachmentSession.value?.epoch === context.sessionEpoch,
  nativeContext: async () => {
    const targetSession = sessionKey.value
    const binding = nativeAttachmentSession.value
    const identity = gatewayAccess.deliveryIdentity
    // A new task has no durable session identity yet. Its ordinary file input
    // and byte upload path remain available without minting native authority.
    if (!targetSession || !binding || binding.key !== targetSession || !platform.gateway.getAttachmentBinding) return null
    const connection = await platform.gateway.getAttachmentBinding()
    if (!connection) return null
    const resolved = await sessionDirectory.resolve({ key: targetSession })
    if (sessionKey.value !== targetSession || nativeAttachmentSession.value?.epoch !== binding.epoch
      || gatewayAccess.deliveryIdentity !== identity || resolved.key !== targetSession) {
      throw new Error('Session changed; select the file again')
    }
    return { gatewayInstanceId: connection.instanceId, sessionKey: targetSession,
      sessionId: resolved.id, sessionEpoch: binding.epoch }
  },
})
const {
  pendingAttachments,
  attachmentWorkBusy,
  onFileInputChange,
  chooseAttachments,
  addAttachments,
  removeAttachment,
  retireAttachments,
  retryAttachment,
  hasPendingAttachmentWork,
  prepareAttachmentsForSend,
} = chatAttachments
watch(
  [inputText, composerText, localPaths, pendingAttachments, selectedSkills, visualizeDraft.snapshot],
  () => {
    composerRevision.value += 1
  },
  { deep: true, flush: 'sync' },
)

let sendCurrentInput: () => void = () => {}
let sendRegeneratedInput: (payload: RegenerateInputPayload, isCurrent: () => boolean) => Promise<boolean> = async () => false
let sendAutomaticInput: () => void = () => {}
let sendUsageBarrierReplay: (payload: {
  text: string
  localPathReferences?: string[]
  forkBeforeMessageId: string
}) => Promise<boolean> = async () => false
let isCompactInFlightForCurrentSession: () => boolean = () => false
let isQueuedDeliveryBlocked: () => boolean = () => false
let isLiveDeliveryBlocked: () => boolean = () => true
let dispatchQueuedItem: (
  item: ChatPendingItem,
  ownerSessionKey?: string,
  preDispatchGuard?: () => boolean,
) => Promise<ChatSendOutcome> = async () => 'not_sent'
const pendingQueueOwnerContext = ref<PendingQueueOwnerContext | null>(null)
const pendingInputWal = props.pendingInputWal ?? createPendingInputWal()
const chatPendingQueue = useChatPendingQueue({
  selectedSkills,
  localPathReferences: localPaths,
  restoreInput,
  sessionKey,
  ownerContext: pendingQueueOwnerContext,
  inputText,
  pendingAttachments,
  pendingSessionIntent,
  isStreaming,
  isBlocked: () => (
    isCompactInFlightForCurrentSession()
    || isQueuedDeliveryBlocked()
    || isLiveDeliveryBlocked()
    || taskOwnership.hasAuthoritativeWork.value
    || acceptanceStopPending.value
    || acceptanceRecoveryPending.value
    || ['resolving', 'unavailable', 'removed', 'error'].includes(
      activeWorkspaceStatus.value,
    )
    || hasPendingAttachmentWork()
    || pendingQueueOwnerContext.value?.sessionKey === sessionKey.value
  ),
  autoResizeTextarea,
  sendCurrentInput: () => sendCurrentInput(),
  resetInputHistory: () => resetComposerInputHistory(),
  hasComposer: () => Boolean(composerRef.value),
  pendingInputWal,
  pendingQueuePolicy: props.pendingQueuePolicy,
  pendingInputQueue,
  connectionState: gatewayConnectionState,
  supportsTurnCommand: command => chatSlashCommands.supportsTurnCommand(command),
  deliveryIdentity,
  composerRevision,
  prepareAttachmentsForSend,
  onPendingPersistenceError: reason => {
    const message = reason === 'pause_failed'
      ? t('chat.pending.pauseSaveFailed')
      : reason === 'order_conflict'
      ? 'Queue order changed in another tab. The server order was restored.'
      : reason === 'attachments_unsupported'
      ? 'Queued attachments are not supported yet. Your draft was kept.'
      : reason === 'wal_failed'
        ? 'Could not save the queued message locally. Your draft was kept.'
        : t('chat.pending.offlineRejected')
    pushToast(message, {
      tone: ['server_rejected', 'order_conflict'].includes(reason) ? 'warn' : 'danger',
    })
  },
  dispatchPendingItem: (item, ownerSessionKey, preDispatchGuard) =>
    dispatchQueuedItem(item, ownerSessionKey, preDispatchGuard),
})
const {
  pendingQueue,
  autoSendPaused: pendingAutoSendPaused,
  canSendFollowup: canSendPendingFollowup,
  pausePendingAutoSend,
  resumePendingAutoSend,
  capturePendingAutoSendResume,
  captureFollowupGuard,
  canQueueMore,
  canReorder: canReorderPendingQueue,
  isReordering: pendingQueueReorderPending,
  busySendMode,
  maxPending,
  enqueuePendingPayload,
  enqueuePendingInput,
  enqueuePendingSteerAttempt,
  removePendingChip,
  beginPendingDelivery,
  settlePendingDelivery,
  cancelDurableItem,
  clearPendingQueue,
  switchPendingQueue,
  adoptPendingQueue,
  recoverPendingQueueHandoff,
  failPendingQueueHandoff,
  editPendingItem,
  popPendingTail,
  popAllPendingIntoComposer,
  beginPendingReorder,
  reorderPendingItem,
  endPendingReorder,
  schedulePendingDrainAfterTerminal,
  flushDeferredPendingDrain,
  cleanup: cleanupPendingQueue,
} = chatPendingQueue
watch([sessionKey, pendingQueue], ([key, items]) => {
  artifactPromptAnnotationsStore.setQueuedDraftIds(key, items.flatMap(item => item.pageContext ? item.draftIds || [] : []))
}, { deep: true, immediate: true, flush: 'sync' })

async function restorePendingAnnotations(pendingUiId: string) {
  try {
    await chatPendingQueue.restoreQueuedAnnotations(pendingUiId, item => {
      if (!item.pageContext) throw new Error('Missing annotation context')
      assertPageContextWithinLimits(item.pageContext)
      const snapshots = pageAnnotationSnapshots(item.pageContext)
      if (!snapshots.length) throw new Error('Missing annotation instructions')
      artifactPromptAnnotationsStore.restoreSnapshots(
        item.ownerSessionKey || sessionKey.value,
        snapshots, item.draftIds,
      )
    })
  } catch {
    pushToast(t('chat.promptAnnotations.updateFailed'), { tone: 'danger' })
  }
}
watch(attachmentWorkBusy, (busy) => {
  if (!busy) flushDeferredPendingDrain()
})

const chatCompaction = useChatCompaction({
  sessionKey,
  schedulePendingDrainAfterTerminal,
  popAllPendingIntoComposer,
})
const {
  compactStatus,
  getCompactionPlacement,
  setCompactInFlight,
  hideCompactStatus,
  beginManualCompactionRequest,
  showCompactionToast,
  handleStreamGenerationChange: handleCompactionStreamGenerationChange,
  cleanup: cleanupCompaction,
} = chatCompaction
const temporaryCompactionRecovery = computed(() => compactStatus.value.durability === 'request_scoped'
  && ['completed', 'emergency_ephemeral'].includes(compactStatus.value.status))
isCompactInFlightForCurrentSession = chatCompaction.isCompactInFlightForCurrentSession

function transcriptCompactionState(status: string): ChatMaintenanceEvent['state'] {
  if (status === 'skipped') return 'skipped'
  if (status === 'stale') return 'stale'
  if (status === 'cancelled') return 'cancelled'
  if (['failed', 'error', 'timed_out'].includes(status)) return 'failed'
  if (['completed', 'emergency_ephemeral'].includes(status)) return 'completed'
  return 'running'
}

// Standalone compaction has no assistant turn to own it. Anchor its lifecycle
// in the transcript at first observation and update that same row by id, so a
// later user turn cannot make the maintenance boundary drift down the page.
watch(compactStatus, (status) => {
  const compactionId = String(status.compactionId || '').trim()
  if (!status.visible || !compactionId) return
  const maintenance: ChatMaintenanceEvent = {
    kind: 'context_compaction',
    compactionId,
    source: status.source || 'manual',
    state: transcriptCompactionState(status.status),
    providerRecovery: status.providerRecovery, httpStatus: status.httpStatus, failureKind: status.failureKind,
    durability: status.durability || '',
    ...(status.detail ? { detail: status.detail } : {}),
    ...(status.reason ? { reason: status.reason } : {}),
  }
  const index = messages.value.findIndex(message => (
    message.role === 'maintenance'
    && message.maintenance?.kind === 'context_compaction'
    && message.maintenance.compactionId === compactionId
  ))
  if (index >= 0) {
    const previous = messages.value[index]!
    messages.value.splice(index, 1, { ...previous, maintenance })
    return
  }
  messages.value.push({
    role: 'maintenance',
    text: '',
    ts: Date.now(),
    clientId: `live-maintenance:context-compaction:${compactionId}`,
    maintenance,
  })
}, { flush: 'sync' })

const chatUsageWidget = useChatUsageWidget({
  usageReporting,
  readOptions: optionalSessionReadOptions,
  sessionKey,
  connectionIdentity: () => JSON.stringify([deliveryIdentity.value, gatewayAccess.subscriptionEpoch, currentEpoch.value]),
  tokenVizEnabled: () => appStore.features.tokenViz,
})
const {
  usageAccum,
  usageModel,
  resetSavingsPopupCooldown,
  saveWidgetState,
  restoreWidgetState,
  loadCurrentSessionUsage,
} = chatUsageWidget

const chatSessionRoute = useChatSessionRoute(sessionKey, () => gatewayAccess.guestSessionOwnerId, { embedded: props.embedded })
const {
  route,
  createSessionKey,
  forgetFreshDraftSession,
  rebindFreshDraftSession,
  draftAgentId,
  goToDraft,
  replaceDraftProject,
  hasLegacyNewChatQuery,
  isDraftRoute,
  persistSession,
  readAgentFromUrl,
  readProjectFromUrl,
  readSessionFromUrl,
  resolveInitialSession,
} = chatSessionRoute

const chatFeatureToggles = useChatFeatureToggles({
  appSettings: injectedAppSettings,
  modelRouting: injectedProviderConfiguration,
  readOptions: optionalSessionReadOptions,
  connectionEpoch: computed(() => gatewayAccess.subscriptionEpoch),
  connectionAvailable: computed(() => gatewayAccess.isAvailable && gatewayAccess.isAuthenticated),
  setGlobalElevatedMode,
  loadCurrentSessionUsage,
})
const {
  routerSlots,
  routerModels,
  modelRoutingMode: globalModelRoutingMode,
  globalImageInputAdmission,
  globalImageInputAdmissionReason,
  modelRoutingCapabilitiesByMode,
  routerVisualEffectsEnabled,
  routerVisualMode,
  routerTierConfigs,
  defaultModelForAgent,
  loadFeatureToggles,
  bindFeatureRefresh,
} = chatFeatureToggles

const composerDefaultModel = computed(() => defaultModelForAgent(
  isProvisionalDraftSession() ? draftAgentId() : agentIdFromSessionKey(sessionKey.value),
))

// Mounted expert persona shown next to the composer controls. The agents.list
// roster is the only source the GUI already reads, and an expert is registered
// under its profession title at install time (agent_install.role_display_name),
// so switching personas is reflected without an extra RPC.
const mountedExpertAgentId = computed(() => (
  isProvisionalDraftSession() ? draftAgentId() : agentIdFromSessionKey(sessionKey.value)
))
const mountedExpert = useMountedExpert(mountedExpertAgentId, { locale })
const mountedExpertLabel = computed(() => mountedExpert.label.value)
// The initial roster fetch is registered next to the live-phase watchers below:
// optional persona metadata must not race the critical startup frames.

const chatSessionModel = useChatSessionModel({
  directory: sessionDirectory,
  sessionKey,
  isDraft: isDraftSurface,
  available: computed(() => gatewayAccess.isAvailable && gatewayAccess.isAuthenticated),
  connectionEpoch: computed(() => gatewayAccess.subscriptionEpoch),
  allowed: optionalSessionRpcAllowed,
})
const { modelName: storedSessionModelName } = chatSessionModel

const sessionRoutingAvailable = computed(() => {
  return gatewayAccess.isAvailable
    && gatewayAccess.isAuthenticated
    && sessionRouting.available()
})
const lastManualChatSelection = useLastManualChatSelection({
  ...(props.embedded ? { storage: props.draftStorage ?? null } : {}),
})
let draftInitialSelection: { key: string; selection: LastManualChatSelection | null } | null = null
function manualSelectionForNewDraft(): LastManualChatSelection | null {
  if (!isDraftSurface()) return null
  if (draftInitialSelection?.key !== sessionKey.value) {
    // Read once per new draft so its mode and pin come from the same manual
    // selection, including a later choice in another tab or mounted composer.
    draftInitialSelection = { key: sessionKey.value, selection: lastManualChatSelection.readLatest() }
  }
  return draftInitialSelection.selection
}
const chatSessionRouting = useChatSessionRouting({
  routing: sessionRouting,
  sessionKey,
  connectionEpoch: computed(() => gatewayAccess.subscriptionEpoch),
  modelSelectionCapable: computed(() => gatewayAccess.sessionsRoutingModelSelection && sessionRoutingAvailable.value),
  globalMode: globalModelRoutingMode,
  recoveredDraftMode: () => readDraftRoutingMode(
    sessionKey.value, props.embedded ? props.draftStorage ?? null : undefined,
  ),
  lastManualMode: () => manualSelectionForNewDraft()?.mode ?? null,
  globalImageInputAdmission,
  globalImageInputAdmissionReason,
  capabilitiesByMode: modelRoutingCapabilitiesByMode,
  available: sessionRoutingAvailable,
  isStreaming,
  isDraft: isDraftSurface,
  notifyError: message => pushToast(
    t('chat.modelRouting.sessionUpdateFailed', { error: message }),
    { tone: 'danger', duration: 8000 },
  ),
})
const {
  mode: modelRoutingMode,
  busy: modelRoutingSettingsBusy,
  mutationBusy: modelRoutingMutationBusy,
  initialRoutingMode,
  imageInputAdmission: sessionImageInputAdmission,
  imageInputAdmissionReason,
} = chatSessionRouting
const newTaskModel = useNewTaskModelSelection({
  ...(props.embedded ? { storage: props.draftStorage ?? null } : {}),
  initialSelection: () => {
    const selection = manualSelectionForNewDraft()
    return selection?.mode === 'off' ? selection.model : null
  },
  catalog: injectedProviderConfiguration,
  catalogAvailable: computed(() => gatewayAccess.isAvailable && gatewayAccess.isAuthenticated
    && (gatewayAccess.chatSendInitialModel || chatSessionRouting.modelSelectionSupported.value)),
  sessionKey,
  isDraft: isProvisionalDraftSession,
  capable: computed(() => gatewayAccess.chatSendInitialModel
    && gatewayAccess.isAvailable && gatewayAccess.isAuthenticated),
  connectionEpoch: computed(() => gatewayAccess.subscriptionEpoch),
  // Provider discovery is an optional network action. The composer starts it
  // when the model picker is explicitly opened, so an unreachable provider
  // cannot delay the first chat/sidebar control requests.
  autoRefresh: false,
  routingMode: modelRoutingMode,
  busy: computed(() => preparingHostSession.value || isStreaming.value || workbenchSessionPreparing.value || modelRoutingSettingsBusy.value
    || acceptanceStopPending.value || acceptanceRecoveryPending.value),
})
const {
  available: newTaskModelAvailable,
  selection: newTaskModelSelection,
  models: newTaskModels,
  loading: newTaskModelsLoading,
  error: newTaskModelsError,
  providerErrors: newTaskModelsProviderErrors,
  disabledReason: newTaskModelDisabledReason,
} = newTaskModel
const composerModelSelectionAvailable = computed(() => isProvisionalDraftSession()
  ? newTaskModelAvailable.value
  : sessionRoutingAvailable.value && chatSessionRouting.modelSelectionSupported.value)
const composerModelSelection = computed(() => isProvisionalDraftSession()
  ? newTaskModelSelection.value : chatSessionRouting.modelSelection.value)
const sessionModelName = computed(() => chatSessionRouting.modelSelectionSupported.value
  ? chatSessionRouting.modelSelection.value?.model ?? null : storedSessionModelName.value)
const composerModelDisabledReason = computed(() => {
  if (isProvisionalDraftSession()) return newTaskModelDisabledReason.value
  if (!composerModelSelectionAvailable.value) return 'unavailable' as const
  return preparingHostSession.value || isStreaming.value || workbenchSessionPreparing.value || modelRoutingMutationBusy.value
    || acceptanceStopPending.value || acceptanceRecoveryPending.value ? 'busy' as const : null
})
watch(
  [newTaskModelSelection, sessionRoutingAvailable],
  ([selection, available]) => {
    // A recovered draft pin was an explicit single-model choice. Reapply its
    // local strategy before sending, without changing the gateway default.
    if (selection && available && isProvisionalDraftSession()) {
      void chatSessionRouting.restoreDraftModelMode()
    }
  },
  { immediate: true },
)
// The routing capability snapshot describes the default model. An explicit
// draft pin must not inherit that model's image restriction. Unknown model
// capabilities remain a gateway admission decision.
const imageInputAdmission = computed(() => {
  const selected = composerModelSelection.value
  if (!selected || modelRoutingMode.value !== 'off') return sessionImageInputAdmission.value
  const descriptor = newTaskModels.value.find(model => (
    model.id === selected.model && model.provider === selected.provider
  ))
  return descriptor?.capabilities.includes('vision') ? 'allowed' as const : 'unknown' as const
})
const newTaskModelSendBlockedReason = computed(() => {
  const conflict = newTaskModel.conflict.value
  return conflict === 'routing' ? t('chat.newTaskModel.routingConflict')
    : conflict === 'unavailable' ? t('chat.newTaskModel.unavailable') : null
})
const sessionRoutingSendBlockedReason = computed(() => (
  modelRoutingMutationBusy.value ? t('chat.composer.routingUpdateBlocked') : ''
))
isQueuedDeliveryBlocked = () => (
  modelRoutingMutationBusy.value
  || (
    hasModelInputImageAttachment(pendingQueue.value[0]?.attachments || [])
    && imageInputAdmission.value === 'blocked'
  )
)
watch(
  [imageInputAdmission, modelRoutingMutationBusy],
  ([admission, busy], [previousAdmission, wasBusy]) => {
    const routingUnblocked = (
      (previousAdmission === 'blocked' && admission !== 'blocked')
      || (wasBusy && !busy)
    )
    if (!routingUnblocked || pendingQueue.value.length === 0) return
    schedulePendingDrainAfterTerminal()
    flushDeferredPendingDrain()
  },
)

const activeSteerCapability = computed<ChatSteerCapability | null>(() => {
  const task = runStatus.value.task
  return task?.steer_capability || task?.steerCapability || null
})
const activeTurnUsesEnsemble = computed(() => (
  String(activeSteerCapability.value?.reason || '').trim()
    === 'ensemble_requires_followup_turn'
))
const activeTurnId = computed(() => (
  String(activeSteerCapability.value?.expected_turn_id || '').trim()
))

const chatRouterDecisionRuntime = useChatRouterDecisionRuntime({
  messages,
  sessionKey,
  isStreaming,
  autoScroll,
  activeTurnUsesEnsemble,
  activeTurnId,
  streamBubble,
  streamHasVisibleOutput,
  startStreaming,
  resetStreamForRouterReplay,
  resetStreamIdleTimer,
  setStreamActivity,
  scrollToBottom,
})
const {
  pendingDecision,
  handleRouterControlReplay,
  resetRouterReplayCursor,
  queueRouterDecision,
  appendEnsembleProgress,
  markEnsembleHandoff,
  updateRouterExecutionModel,
  flushPendingRouterDecision,
  clearPendingRouterDecision,
  bindRouterDecisionToModelCall,
  freezeActiveTurnRoutingMode,
} = chatRouterDecisionRuntime

watch(
  [
    activeTurnUsesEnsemble,
    activeTurnId,
    () => messages.value.length,
  ],
  ([usesEnsemble, expectedTurnId]) => {
    if (usesEnsemble) freezeActiveTurnRoutingMode(expectedTurnId)
  },
  { immediate: true },
)

// Gate the live answer's reveal to a [MIN,MAX] window so the model-router panel
// decides (and animates) first, then the answer follows. Self-cleans via the
// composable's onScopeDispose.
const { answerRevealOpen, revealNow } = useChatAnswerReveal({
  isStreaming,
  routerEnabled: computed(() => modelRoutingMode.value !== 'off'),
  routerVisualEffectsEnabled,
  routerDecided: () => pendingDecision.value,
})

let switchToPlanSession: (key: string) => void | Promise<unknown> = () => {}
let planMutationAccepted: () => void = () => {}
const chatPlans = useChatPlans({
  planCenter,
  sessionKey,
  currentEpoch,
  isStreaming,
  inputText,
  createSessionKey,
  agentId: () => agentIdFromSessionKey(sessionKey.value),
  switchToSession: key => switchToPlanSession(key),
  focusComposer: () => composerRef.value?.focusTextarea(),
  notifyError: message => pushToast(
    t('chat.plan.actionFailed', { error: message }),
    { tone: 'danger', duration: 8000 },
  ),
  onMutationAccepted: () => planMutationAccepted(),
  isDraft: isDraftSurface,
})
const {
  collaboration,
  initialCollaborationMode,
  currentPlan,
  currentPlanRevisionId,
  planPresentations,
  presentationPending: planPresentationPending,
  activePlanRun,
  modeBusy: planModeBusy,
  modeAppliesNextTurn: planModeAppliesNextTurn,
  pendingAction: planActionPending,
  replanTarget,
  replanActive,
} = chatPlans

watch(sessionViewCache.generation, () => clearAssistantActivityExpansionState(sessionKey.value), { flush: 'sync' })
function invalidateDeletedSessionViews(event: Event) {
  for (const key of localSessionsDeletedDetail(event)?.keys ?? []) sessionViewCache.invalidate(key)
}
window.addEventListener(LOCAL_SESSIONS_DELETED_EVENT, invalidateDeletedSessionViews)
onScopeDispose(() => window.removeEventListener(LOCAL_SESSIONS_DELETED_EVENT, invalidateDeletedSessionViews))
const renderSourceMessages = sessionViewCache.messages
const chatRenderedMessages = useChatRenderedMessages({
  messages: renderSourceMessages,
  isPreview: sessionViewCache.showingPreview,
  interruptState,
  sessionKey,
  routerSlots,
  routerModels,
  routerTierConfigs,
  routerVisualEffectsEnabled,
  routerVisualMode,
  isStreaming,
  currentPlanRevisionId,
  renderMarkdown,
  stripGeneratedArtifactMarkers,
  stripTimePrefix,
  isSubagentCompletionMessage,
  timeTranslator: t,
})
const { renderedMessages } = chatRenderedMessages
const {
  hasNewDeliverable,
  acknowledge: acknowledgeDeliverableUpdate,
} = useDeliverableUpdateIndicator({
  sessionKey,
  messages: renderedMessages,
  isStreaming,
})
const sessionCreationRouterPresentation = computed(() => (
  projectSessionCreationRouterPresentation(renderedMessages.value, isStreaming.value)
))
const visibleRenderedMessages = computed(() => sessionCreationRouterPresentation.value.messages)
const findContextMessages = ref<ChatMessage[] | null>(null)
const findContextRendered = useChatRenderedMessages({
  messages: computed(() => findContextMessages.value ?? []),
  sessionKey, routerSlots, routerModels, routerTierConfigs,
  routerVisualEffectsEnabled, routerVisualMode,
  renderMarkdown, stripGeneratedArtifactMarkers, stripTimePrefix,
  isSubagentCompletionMessage, timeTranslator: t,
})
const findDisplayMessages = computed(() => findContextMessages.value
  ? findContextRendered.renderedMessages.value
  : projectInitialCompactionRows(visibleRenderedMessages.value, {
    sessionKey: sessionKey.value,
    historySessionKey: historySessionKey.value,
    initialHistoryStatus: historyState.value.initialLoadStatus,
    retrying: historyState.value.retrying,
    showingPreview: sessionViewCache.showingPreview.value,
    compactionId: compactStatus.value.compactionId,
  }))

function shouldRenderRouterStrip(_message: ChatRenderedMessage): boolean {
  // Always surface the router strip — the live ensemble strip is the primary
  // surface for the synthesizing process and no longer defers to activity.
  return true
}

const aiGeneratedLabel = computed(() => t('chat.aiGeneratedLabel'))

const chatShareExport = useChatShareExport({
  threadRef,
  title: shareTitle,
  aiGeneratedLabel: () => aiGeneratedLabel.value,
})

const preserveHistoryLiveTail = computed(() =>
  isStreaming.value || ['queued', 'running', 'approval_pending'].includes(runStatus.value.status),
)

const chatHistory = useChatHistory({
  sessionReadLeaseReader: sessionReadLifecycle,
  sessionKey,
  deliveryIdentity,
  messages,
  threadRef,
  lastHeaderRole,
  lastHeaderDay,
  preserveLiveTail: preserveHistoryLiveTail,
  autoScroll,
  scrollEpoch,
  canApplyViewportCorrection: () => !historyNavigationScrollLock.locked,
  stripTimePrefix,
  scrollToBottom,
  onHistoryInstalled: (key, compactions) => sessionViewCache.historyInstalled(key, true, compactions),
  initialWindowSize: () => sessionViewCache.showingPreview.value ? sessionViewCache.messages.value.length : 0,
  onTerminalTask: outcome => {
    const taskId = outcome.taskId || ''
    if (!taskId) return
    const ownsLiveStream = activeStreamTaskId.value === taskId
    const ownsRunStatus = chatTaskId(runStatus.value.task) === taskId
    if (sessionViewCache.presentation.value?.stoppableTaskId === taskId) {
      // Durable completion supersedes the cached in-progress picture, even if
      // transport recovery has not installed a new live snapshot yet.
      sessionViewCache.retirePreview(sessionKey.value)
    }
    // An older finished turn does not resolve the current owner's hydration.
    taskOwnership.noteTerminal(taskId, ownsLiveStream || ownsRunStatus)
    if (ownsLiveStream) {
      resetStreamLiveTurnState()
      activeStreamTaskId.value = outcome.status === 'cancelled'
        ? STOPPED_STREAM_TASK_ID
        : FINISHED_STREAM_TASK_ID
    }
    if (ownsLiveStream || ownsRunStatus) {
      applySessionRunState({
        run_status: outcome.status === 'cancelled'
          ? 'cancelled'
          : outcome.status === 'failed' ? 'failed' : 'idle',
        active_task: null,
        last_task: { task_id: taskId, status: outcome.status },
      })
    }
  },
})
const historyDetails = useChatHistoryDetails({ sessionKey, messages })
const {
  historySessionKey,
  historyState,
  loadHistory,
  loadEarlierHistory,
  retryHistory: retryHistoryRequest,
  scheduleHistorySync,
  cancelActiveHistory,
  markSessionMissing,
  cleanup: cleanupHistory,
} = chatHistory
const sessionMessageSearch = inject(SESSION_MESSAGE_SEARCH_KEY, null)
const findPresentation = useChatFindPresentation({
  sessionKey,
  source: sessionMessageSearch,
  messages: visibleRenderedMessages,
  displayMessages: findDisplayMessages,
  contextMessages: findContextMessages,
  project: chatHistory.projectHistoryPage,
  list: messageListRef,
  thread: threadRef,
  autoScroll,
  focusComposer: () => composerRef.value?.focusTextarea(),
})
const chatFind = useChatFind({
  sessionKey,
  foregroundBusy: preserveHistoryLiveTail,
  identity: computed(() => JSON.stringify([deliveryIdentity.value, currentEpoch.value])),
  search: sessionMessageSearch,
  onOpen: findPresentation.capture,
  onReset: restore => { void findPresentation.reset(restore) },
  onClear: findPresentation.clear,
  onSelect: findPresentation.select,
})
watch(chatFind.open, value => { findOwnsViewport.value = value }, { flush: 'sync' })
watch(() => historyState.value.sessionMissing, missing => {
  if (missing) sessionViewCache.invalidate(sessionKey.value)
}, { flush: 'sync' })
watch([
  () => historyState.value.initialLoadStatus,
  () => historyState.value.loading,
  () => historyState.value.canonicalAvailable,
  () => historyState.value.recoveryError,
], ([status, loading, canonicalAvailable, recoveryError]) => {
  if (historySessionKey.value === sessionKey.value && !loading && (status === 'error' || recoveryError
    || (status === 'ready' && canonicalAvailable === false))) {
    // Legacy or retained history remains readable after a failed refresh. It
    // cannot populate a verified cache, but must not hide the ongoing live
    // turn. An epoch refresh can finish without changing the ready status.
    sessionViewCache.historyInstalled(sessionKey.value, false)
  }
}, { flush: 'sync' })

function cancelInitialSessionPin() {
  if (initialSessionPinFrame !== null) {
    cancelAnimationFrame(initialSessionPinFrame)
    initialSessionPinFrame = null
  }
}

function beginSessionScrollEpoch() {
  cancelActiveThreadNavigation()
  scrollEpoch.value += 1
  sessionScrollSwitching = true
  sessionScrollInputEpoch = null
  sessionScrollBaseline = threadRef.value
    ? {
        top: threadRef.value.scrollTop,
        height: threadRef.value.scrollHeight,
        clientHeight: threadRef.value.clientHeight,
      }
    : null
  cancelInitialSessionPin()
  cancelVirtualScroll()
  activeTouchIdentifier = null
  questionnaireTouch = null
  activePointerId = null
  sourceLessScrollPointerId = null
  activeHistoryNavigationEpoch = null
  activeHistoryNavigationSessionKey = ''
  conversationMinimapRef.value?.cancelNavigation()
  historyNavigationScrollLock.finish()
  resetReaderScrollTracking()
  clearPendingComposerScrollIntent()
  if (threadRef.value) clearProgrammaticScroll(threadRef.value)
  // A warm return restores the reader's position; first visits start at the
  // live edge. Any new reader gesture still wins over pending restoration.
  autoScroll.value = sessionViewCache.restoredViewport.value?.followLiveEdge ?? true
}

function scheduleInitialSessionPin(epoch: number) {
  cancelInitialSessionPin()
  void nextTick(() => {
    if (
      epoch !== scrollEpoch.value
      || !sessionScrollSwitching
      || sessionScrollInputEpoch === epoch
    ) {
      if (epoch === scrollEpoch.value) sessionScrollSwitching = false
      return
    }
    initialSessionPinFrame = requestAnimationFrame(() => {
      initialSessionPinFrame = null
      if (
        epoch !== scrollEpoch.value
        || sessionScrollInputEpoch === epoch
        || (!isNewChatLanding.value && !sessionViewCache.showingPreview.value && sessionKey.value !== historySessionKey.value)
      ) {
        if (epoch === scrollEpoch.value) sessionScrollSwitching = false
        return
      }
      const thread = threadRef.value
      if (thread && bottomSentinelRef.value) {
        const saved = sessionViewCache.restoredViewport.value
        if (saved) messageListRef.value?.restoreViewport?.(saved)
        else messageListRef.value?.scrollToEnd({ behavior: 'auto' })
      }
      sessionScrollSwitching = false
    })
  })
}

watch(sessionKey, beginSessionScrollEpoch, { flush: 'sync' })
watch(
  () => [sessionKey.value, historySessionKey.value, sessionViewCache.ready.value, sessionViewCache.showingPreview.value] as const,
  ([activeKey, loadedKey, ready, preview]) => {
    if (
      !sessionScrollSwitching
      || !activeKey
      || (!preview && (activeKey !== loadedKey || !ready))
    ) return
    scheduleInitialSessionPin(scrollEpoch.value)
  },
  { flush: 'post' },
)
planMutationAccepted = () => scheduleHistorySync()

const steerDelivery = useChatSteerDelivery({
  sessionKey,
  activeTurnId: activeStreamTaskId,
  messages,
  pendingQueue,
  checkpointForUserMessage: (turnId, boundaryKey) =>
    chatStream.checkpointForUserMessage?.(turnId, boundaryKey),
  acknowledgeSteerBoundary: (boundaryKey, modelCallId, iteration) =>
    chatStream.acknowledgeSteerBoundary?.(boundaryKey, modelCallId, iteration),
  scheduleHistorySync,
  removePendingItem: item => settlePendingDelivery(item, 'accepted'),
  restoreSteerIntoComposer: (text, paths) => appendComposerText(text, paths),
  onProjected: () => {
    autoScroll.value = true
    scrollToBottom()
  },
})

// The durable artifact index fills gaps left by the bounded/compacted message
// history. History and the in-flight ArtifactEvent stream remain live fallback
// sources for mixed-version gateways and list-refresh races.
const chatSessionArtifacts = useSessionArtifacts({
  catalog: artifactWorkbench.artifacts,
  sessionKey,
  messages,
  streamArtifacts,
})
const {
  artifacts: sessionArtifacts,
  load: loadSessionArtifacts,
  loadAfterReconnect: loadSessionArtifactsAfterReconnect,
  reset: resetSessionArtifacts,
  cleanup: cleanupSessionArtifacts,
} = chatSessionArtifacts

const voiceInput = useVoiceInput(injectedAudioTranscription, async () => {
  const key = sessionKey.value
  const epoch = currentEpoch.value
  if (!key) return {}
  const resolved = await sessionDirectory.resolve({ key })
  if (key !== sessionKey.value || epoch !== currentEpoch.value) throw new Error('Recording session changed')
  return { sessionKey: key, sessionId: resolved.id, sessionEpoch: epoch }
})
const {
  voiceBusy,
  voiceRecording,
  toggleVoiceInput,
  cleanup: cleanupVoiceInput,
} = voiceInput
watch([sessionKey, currentEpoch], () => voiceInput.cancel(), { flush: 'sync' })

// Gate the composer mic button on real transcription readiness. onboarding.status
// resolves whether audio is enabled AND an ElevenLabs key is present server-side
// (including env-var keys the browser can't see), so audioConfigured is a true
// "voice will work" signal — this keeps the button from being clicked into a
// guaranteed failure. It's the same snapshot the empty-state chips read.
const voiceCapability = useSetupStatus<{ audioConfigured?: boolean }>(injectedSetupWorkflow, {
  allowed: optionalSessionRpcAllowed,
})
const voiceReady = computed(() => voiceCapability.data.value?.audioConfigured === true)

const { readMessageText } = useChatMessageContent(sessionKey)
const messageActionSessionIdentity = () => JSON.stringify([sessionKey.value, currentEpoch.value])
const chatMessageActions = useChatMessageActions({
  pendingAttachments,
  attachmentWorkBusy: () => attachmentWorkBusy.value,
  sessionIdentity: messageActionSessionIdentity,
  readMessageText,
  selectedSkills,
  localPathReferences: localPaths,
  restoreInput,
  messages,
  inputText,
  isStreaming,
  sanitizeCopyText,
  stripTimePrefix,
  autoResizeTextarea,
  readAttachments: (message, signal) => recoverMessageAttachments(artifactWorkbench.content, message, sessionKey.value, signal),
  sendRegeneratedInput: (payload, isCurrent) => sendRegeneratedInput(payload, isCurrent),
  notifyAttachmentRecoveryFailed: name => pushToast(t('chat.toast.couldNotReadFile', { name }), { tone: 'danger' }),
  sendUsageBarrierReplay: payload => sendUsageBarrierReplay(payload),
  focusComposer: () => composerRef.value?.focusTextarea(),
  pendingForkBeforeMessageId,
  aiGeneratedLabel: () => aiGeneratedLabel.value,
  canDeliver: () => (
    !composerSendBlockedMessage.value
    && !deliveryBlockedReason.value
  ),
  notifyDeliveryBlocked: () => {
    const reason = deliveryBlockedReason.value || composerSendBlockedMessage.value
      || (attachmentWorkBusy.value ? t('chat.toast.waitAttachments') : '')
    if (reason) pushToast(reason, { tone: 'info' })
  },
  notifyMessagePending: () => pushToast(t('chat.toast.messageStillSaving'), { tone: 'info' }),
  notifyEditBlocked: () => pushToast(t('chat.pending.editWhileStreaming'), { tone: 'info' }),
})
const {
  copyMessage,
  regenerateMessage,
  editMessage,
  cancelEdit,
} = chatMessageActions

async function handleRegenerateMessage(
  message: ChatRenderedMessage,
  settle?: (accepted: boolean) => void,
) {
  const accepted = await regenerateMessage(message)
  settle?.(accepted)
}

let applyPendingUserInputSnapshot: (snapshot: SessionReadMetadata) => void = () => {}
let applyGoalSnapshot: (snapshot: SessionReadMetadata) => void = () => {}
watch(
  [sessionKey, deliveryIdentity, currentEpoch, () => gatewayAccess.subscriptionEpoch],
  (values, previous) => {
    const [key, identity, epoch, connectionEpoch] = values
    const [previousKey, previousIdentity, previousEpoch, previousConnectionEpoch] = previous
    if (previousIdentity !== null && identity !== previousIdentity) workbenchIdentityRevision++
    // Delivery identity hashing runs alongside startup. Its first Hello-backed
    // publication belongs to the same read; losing/replacing a proven identity
    // or changing the connection/session still invalidates retained metadata.
    const initialProof = previousIdentity === null && identity !== null
      && key === previousKey && epoch === previousEpoch && connectionEpoch === previousConnectionEpoch
      && workbenchMetadataScope === JSON.stringify([key, null, connectionEpoch, epoch])
    workbenchMetadataScope = initialProof ? JSON.stringify([key, identity, connectionEpoch, epoch]) : null
  },
  { flush: 'sync' },
)
const chatSessionSubscription = useChatSessionSubscription({
  sessionReadLeaseReader: sessionReadLifecycle,
  conversationRuntime,
  sessionKey,
  lastStreamSeq,
  runStatus,
  isStreaming,
  hasActiveInterrupt: computed(() =>
    Array.from(interruptState.value.values()).some(state => !state.resolution)),
  activeStreamTaskId,
  activeTaskGroups,
  taskOwnership,
  ownershipHydrationRequired: () => pendingSessionIntent.value !== 'new_chat',
  acceptanceStopPending,
  sessionRunStatus,
  startStreaming,
  reconcileStreamTaskClock,
  loadHistory,
  resetStreamIdleTimer,
  resetStreamLiveTurnState,
  onStreamGenerationReset: () => {
    sessionViewCache.invalidate()
    chatCompaction.handleGatewayRestart()
  },
  onLiveSnapshot: snapshot => restoreLiveTurnSnapshot(snapshot),
  onReadEpoch: (key, epoch) => {
    const viewGeneration = sessionViewCache.generation.value
    sessionViewCache.observeEpoch(key, epoch)
    if (viewGeneration !== sessionViewCache.generation.value) {
      scheduleHistorySync()
    }
  },
  onReadStarted: () => {
    sessionViewCache.beginLiveRead(sessionKey.value)
    presentationMetadataReady.value = false
    conversationSessionRuntime.events.invalidateConsumption(sessionKey.value)
    rpcEventHandlers.beginRecovery()
  },
  reconcileHistory: () => chatHistory.reconcileHistory(),
  onReconciliationInstalled: async () => {
    await chatApprovals.reconcile()
  },
  onSnapshotInstalled: () => {
    if (!rpcEventHandlers.finishRecovery()) {
      throw new SessionReadFailure('busy', 'Session projection could not consume the buffered events; retrying the latest snapshot.', true)
    }
  },
  onAuthoritativeIdle: () => {
    if (pendingQueueOwnerContext.value?.sessionKey !== sessionKey.value) {
      activeRunModeLock.value = null
    }
    const taskId = activeStreamTaskId.value
    if (
      taskId
      && taskId !== PENDING_STREAM_TASK_ID
      && taskId !== STOPPED_STREAM_TASK_ID
    ) {
      schedulePendingDrainAfterTerminal()
    }
  },
  onRunModeLock: lock => {
    if (lock.locked === false) return
    if (isRecognizedSandboxRunMode(lock.runMode)) {
      activeRunModeLock.value = normalizeSandboxRunMode(lock.runMode)
    } else if (activeRunModeLock.value === null) {
      activeRunModeLock.value = preferredRunMode.value
    }
  },
  beginSessionMetadataResolution: key => {
    if (pendingSessionIntent.value === 'new_chat') return -1
    const scope = JSON.stringify([
      key, gatewayAccess.deliveryIdentity, gatewayAccess.subscriptionEpoch, currentEpoch.value,
    ])
    const refresh = Boolean(gatewayAccess.deliveryIdentity && workbenchMetadataScope === scope)
    workbenchMetadataScope = scope
    const preserveCurrent = workbenchMaterializedSessionKey === key
    workbenchMaterializedSessionKey = ''
    if (refresh && !preserveCurrent) return activeProjectWorkspace.beginSessionRefresh(key)
    return preserveCurrent ? activeProjectWorkspace.beginSessionResolution(key, true)
      : activeProjectWorkspace.beginSessionVisit(key)
  },
  onSessionMetadata: (key, generation, metadata) => {
    if (generation < 0) return
    if (key === sessionKey.value && props.expectedWorkspaceId !== undefined) {
      workspaceBindingMismatch.value = (metadata.workspaceId ?? null) !== props.expectedWorkspaceId
    }
    const connectionEpoch = gatewayAccess.subscriptionEpoch
    const sessionEpoch = metadata.epoch ?? currentEpoch.value
    const identityRevision = workbenchIdentityRevision
    const isCurrent = () => !chatViewDisposed && key === sessionKey.value
      && connectionEpoch === gatewayAccess.subscriptionEpoch && sessionEpoch === currentEpoch.value
      && identityRevision === workbenchIdentityRevision
    const cached = projectWorkspaces.workspaces.value.find(item => item.id === metadata.workspaceId)
    // Subscription installs this metadata's epoch in onSnapshot immediately
    // after this callback. Validate/project after that installation so a cold
    // session with a nonzero epoch cannot invalidate its own workspace read.
    void Promise.resolve().then(() => {
      const registered = projectWorkspaceFromSessionRead(metadata.projectWorkspace)
      const validated = registered ? projectWorkspaces.getValidatedWorkspace(registered.id, registered.path) : undefined
      return applySessionProjectWorkspaceMetadata({
        state: activeProjectWorkspace, sessionKey: key, generation,
        metadata: {
          workspaceId: metadata.workspaceId ?? undefined,
          projectWorkspace: registered,
          projectWorkspaceDeferred: metadata.projectWorkspaceDeferred,
          epoch: sessionEpoch,
        },
        cachedWorkspace: cached ? activeSnapshot(cached) : null,
        validatedWorkspace: validated ? validated.workspace ? activeSnapshot(validated.workspace) : null : undefined,
        loadWorkspaces: async () => (await projectWorkspaces.loadWorkspaces({ timeoutMs: 7_000 }))
          .map(workspace => activeSnapshot(workspace)),
        isCurrent,
      })
    }).then(() => {
      // The first snapshot establishes the session epoch after the read began.
      // Remember the installed context, not the pre-bootstrap unknown epoch.
      if (isCurrent() && activeWorkspaceStatus.value !== 'resolving' && activeWorkspaceStatus.value !== 'error') {
        workbenchMetadataScope = JSON.stringify([
          key, gatewayAccess.deliveryIdentity, connectionEpoch, sessionEpoch,
        ])
      }
    })
  },
  onSessionMetadataError: (key, generation) => {
    if (generation < 0) return
    activeProjectWorkspace.failSessionResolution(key, generation)
  },
  onSessionMissing: markSessionMissing,
  onSnapshot: snapshot => {
    const viewGeneration = sessionViewCache.generation.value
    sessionViewCache.observeEpoch(snapshot.sessionKey, snapshot.epoch)
    if (viewGeneration !== sessionViewCache.generation.value) {
      // History can beat metadata on a warm return. A changed incarnation
      // needs a new fenced history read before the presentation barrier opens.
      scheduleHistorySync()
    }
    if (snapshot.sessionKey === sessionKey.value) {
      nativeAttachmentSession.value = typeof snapshot.epoch === 'number' && Number.isSafeInteger(snapshot.epoch)
        && snapshot.epoch >= 0 ? { key: snapshot.sessionKey, epoch: snapshot.epoch } : null
    }
    chatSessionRouting.applyBootstrap(snapshot)
    chatPlans.applyBootstrap(snapshot)
    taskProgress.applySnapshot(snapshot)
    applyGoalSnapshot(snapshot)
    applyPendingUserInputSnapshot(snapshot)
    presentationMetadataReady.value = true
  },
})
const {
  subscribeSession,
  reconcileSession,
  retrySessionMetadata,
  cancelActiveSubscription,
  streamGeneration,
  observeStreamGeneration,
} = chatSessionSubscription
watch(streamGeneration, (generation, previousGeneration) => {
  handleCompactionStreamGenerationChange(generation, previousGeneration)
}, { flush: 'sync' })
applySessionRunState = chatSessionSubscription.applySessionRunState

const chatSessionBootstrap = useChatSessionBootstrap({
  sessionKey,
  isProvisionalDraft: isProvisionalDraftSession,
  sessionReadLifecycle,
  loadHistory: async (context, retry) => (
    retry
      ? await retryHistoryRequest(context)
      : await loadHistory({}, context)
  ),
  subscribeSession,
  reconcileSession,
  connectionState: gatewayConnectionState,
  metadataRecoveryError: chatSessionSubscription.metadataRecoveryError,
  retryMetadata: () => retrySessionMetadata(),
  incidentScope: () => deliveryIdentity.value ?? '',
  cancelHistory: cancelActiveHistory,
  cancelSubscription: cancelActiveSubscription,
})
const {
  livePhase,
  startSessionBootstrap: startSessionBootstrapCoordinator,
  cancelSessionBootstrap: cancelSessionBootstrapCoordinator,
  retryHistory: retryHistoryCoordinator,
  retryLive: retryLiveCoordinator,
  handleConnectionState: handleSessionConnectionStateCoordinator,
  setSessionHandoffTarget,
  isSessionBootstrapCurrent,
} = chatSessionBootstrap
watch([livePhase, presentationMetadataReady, chatSessionSubscription.metadataRecoveryError], ([phase, metadataReady, error]) => {
  // Degraded transport must not hide readable history indefinitely. It still
  // grants no task authority; canStop/send retain their own admission checks.
  if (phase === 'ready' && metadataReady) sessionViewCache.liveInstalled(sessionKey.value)
  else if (phase === 'degraded' || (phase === 'ready' && error)) sessionViewCache.liveInstalled(sessionKey.value, false)
}, { flush: 'sync' })

function holdOptionalRpcAdmission() {
  if (!releaseOptionalRpcAdmission) {
    releaseOptionalRpcAdmission = acquireSessionBootstrapAdmission()
  }
  return ++optionalRpcAdmissionGeneration
}

function releaseOptionalRpcAdmissionAfter(
  promises: readonly Promise<unknown>[],
  admissionGeneration: number,
) {
  void Promise.allSettled(promises).then(() => {
    if (admissionGeneration !== optionalRpcAdmissionGeneration) return
    releaseOptionalRpcAdmission?.()
    releaseOptionalRpcAdmission = null
  })
}

function trackSessionBootstrapAdmission<T extends {
  criticalRequestsQueued: Promise<void>
}>(run: T): T {
  const admissionGeneration = holdOptionalRpcAdmission()
  releaseOptionalRpcAdmissionAfter(
    [run.criticalRequestsQueued],
    admissionGeneration,
  )
  return run
}

let postBootstrapMetadataStarted = false
function startPostBootstrapMetadata() {
  if (postBootstrapMetadataStarted) return
  postBootstrapMetadataStarted = true
  pendingFeatureToggleRefresh = false
  void refreshPostBootstrapMetadata()
  void loadFeatureToggles().then(() => {
    if (!chatViewDisposed) unsubs.push(bindFeatureRefresh(scheduleHistorySync))
  })
  loadSlashCommands()
}

function schedulePostBootstrapMetadata(
  run: {
    generation: number
    criticalRequestsQueued: Promise<void>
  },
  key: string,
) {
  if (postBootstrapMetadataStarted) return
  void run.criticalRequestsQueued.then(
    () => {
      if (
        postBootstrapMetadataStarted
        || chatViewDisposed
        || sessionKey.value !== key
        || !isSessionBootstrapCurrent(run.generation, key)
      ) return
      startPostBootstrapMetadata()
    },
    () => {},
  )
}

function bindSessionBootstrapRun<T extends SessionBootstrapRun>(run: T, key: string): T {
  const tracked = trackSessionBootstrapAdmission(run)
  // The subscription snapshot normally carries routing. Older Gateways may
  // omit it, so queue a bounded fallback only after the critical live/history
  // frames. A session-key watcher must never put routing.get in front of the
  // target subscribe during a same-socket handoff.
  void tracked.criticalRequestsQueued.then(
    () => {
      if (
        chatViewDisposed
        || sessionKey.value !== key
        || !isSessionBootstrapCurrent(tracked.generation, key)
        || chatSessionRouting.hasAuthoritativeSnapshot.value
      ) return
      void chatSessionRouting.load()
    },
    () => {},
  )
  schedulePostBootstrapMetadata(tracked, key)
  return tracked
}

function startSessionBootstrap(options?: {
  includeHistory?: boolean
  force?: boolean
}) {
  bindFreshGuestDraft()
  const key = sessionKey.value
  return bindSessionBootstrapRun(startSessionBootstrapCoordinator(options), key)
}

function resumeSessionBootstrap(run: SessionBootstrapRun) {
  const key = sessionKey.value
  const tracked = bindSessionBootstrapRun(run, key)
  void tracked.live.then(outcome => {
    if (
      outcome.authoritative
      && sessionKey.value === key
      && isSessionBootstrapCurrent(tracked.generation, key)
    ) void handleAuthoritativeSessionSubscription(key)
  }).catch(() => {})
  void tracked.criticalRequestsQueued.then(
    () => {
      if (
        chatViewDisposed
        || sessionKey.value !== key
        || !isSessionBootstrapCurrent(tracked.generation, key)
      ) return
      void loadCurrentSessionUsage()
      void refreshPostBootstrapMetadata()
    },
    () => {},
  )
}

function retryHistory() {
  return retryHistoryCoordinator()
}

function retryLive(explicit = true) {
  return retryLiveCoordinator(explicit)
}

async function retrySessionRecoveryNotice() {
  if (!recoveryNoticeState.value?.startsWith('live-')) return retryHistory()
  if (!chatSessionBootstrap.liveRecoveryRequiresReload.value) return retryLive()
  // Flush the current draft watcher before the explicit page reload.
  await nextTick()
  await chatAttachments.flushAttachmentDraft()
  window.location.reload()
}

function cancelSessionBootstrap(unsubscribe = true) {
  optionalRpcAdmissionGeneration += 1
  cancelSessionBootstrapCoordinator(unsubscribe)
}

function handleSessionConnectionState(
  state: string,
  includeHistory = true,
) {
  if (state === 'connected') bindFreshGuestDraft()
  const run = handleSessionConnectionStateCoordinator(state, includeHistory)
  if (
    run
    && (historyState.value.initialLoadStatus === 'loading'
      || livePhase.value === 'connecting')
  ) {
    return trackSessionBootstrapAdmission(run)
  }
  return run
}

function bindFreshGuestDraft() {
  if (
    pendingSessionIntent.value !== 'new_chat'
    || messages.value.length > 0
    || isStreaming.value
    || acceptanceRecoveryPending.value
    || acceptanceStopPending.value
    || activeStreamTaskId.value
    || activeTaskGroups.value.size > 0
    || pendingQueue.value.length > 0
    || pendingQueueOwnerContext.value
  ) return
  rebindFreshDraftSession(key => {
    // Hello owns the namespace. Cancel the captured pre-Hello lease before
    // ready() continuations can subscribe with its provisional owner key.
    cancelSessionBootstrap()
    draftPersistence.rebindCurrentDraft(key)
    // A change of authority preserves the editor but requires explicit Send.
    pendingAutoSend.value = ''
    pendingAutoSendSessionKey.value = ''
    persistDraftHistoryState()
  })
}

const isSessionHydrating = computed(() => livePhase.value === 'connecting')
const liveSendBlockedReason = computed<string | null>(() => {
  if (!sessionKey.value || livePhase.value === 'ready') return null
  return t(
    livePhase.value === 'degraded'
      ? 'chat.liveSendBlockedDegraded'
      : 'chat.liveSendBlockedConnecting',
  )
})
const promptAnnotationSendBlockedReason = computed<string | null>(() =>
  promptAnnotationBlockedMessage() || null)
const deliveryBlockedReason = computed<string | null>(() => (
  sessionRoutingSendBlockedReason.value || liveSendBlockedReason.value
))
const baseSendBlockedReason = computed<string | null>(() => (
  (props.ownerBlocked || preparingHostSession.value ? t('chat.liveSendBlockedConnecting') : null)
  || (workspaceBindingMismatch.value ? t('workbench.newPanel.workspaceNotReady') : null)
  || (projectBindingBusy.value || workbenchSessionPreparing.value ? t('workspaces.activeProjectResolving') : null)
  || deliveryBlockedReason.value
))
const queuedSendBlockedReason = computed<string | null>(() => (
  baseSendBlockedReason.value || newTaskModelSendBlockedReason.value
))
const effectiveSendBlockedReason = computed<string | null>(() => (
  baseSendBlockedReason.value || promptAnnotationSendBlockedReason.value
  || newTaskModelSendBlockedReason.value
))
const provenSessionDelivery = ref<{
  key: string; identity: string; withoutProject: boolean
} | null>(null)
watch(
  [sessionKey, deliveryIdentity, () => gatewayAccess.isAvailable, livePhase, activeWorkspaceStatus],
  ([key, identity, available, live, workspaceStatus]) => {
    if (available && live === 'ready' && key && identity) {
      provenSessionDelivery.value = { key, identity, withoutProject: workspaceStatus === 'none' }
    }
  },
)
const offlineQueueIdentity = computed<string | null>(() => {
  const identity = deliveryIdentity.value
  const proven = provenSessionDelivery.value
  if (
    gatewayAccess.isAvailable || gatewayAccess.requiresCredential
    || !identity || proven?.identity !== identity || proven.key !== sessionKey.value
    || !proven.withoutProject
    || pendingSessionIntent.value || pendingForkBeforeMessageId.value
    || boundWorkspaceId.value || pendingWorkspaceId.value
    || goalDraftArmed.value || replanActive.value || collaboration.value.mode !== 'default'
    || forkTransition.value || acceptanceRecoveryPending.value || acceptanceStopPending.value
    || sendableAnnotationDraftIds.value.length > 0 || hasPendingAttachmentWork()
    || promptAnnotationSendBlockedReason.value
    || /^[!/]/.test(inputText.value.trim())
  ) return null
  return identity
})
isLiveDeliveryBlocked = () => Boolean(liveSendBlockedReason.value)
watch(
  livePhase,
  phase => { if (!props.embedded) appStore.setChatLivePhase(phase) },
  { immediate: true },
)
watch(livePhase, (phase, previousPhase) => {
  if (
    phase !== 'ready'
    || previousPhase === 'ready'
    || pendingQueue.value.length === 0
  ) return
  schedulePendingDrainAfterTerminal()
  flushDeferredPendingDrain()
})
// Optional persona metadata (agents.list) may start only once the critical
// startup frames are queued: optionalSessionRpcAllowed opens only after
// subscribe/snapshot/chat.history have been queued for admission. The phase
// becoming 'loading' alone is too early on its own (the hint would race ahead
// of the gateway's serial dispatch queue).
// Draft surfaces have no session bootstrap: the chip resolves from the recents
// roster/i18n cache, and the picker refreshes the live roster when it opens.
watch(
  [optionalSessionRpcAllowed, () => chatSessionBootstrap.historyPhase.value, sessionKey],
  ([admitted, historyPhaseNow, key]) => {
    if (admitted && historyPhaseNow !== 'idle' && key) void mountedExpert.load()
  },
)
watch(mountedExpertAgentId, () => {
  if (
    optionalSessionRpcAllowed.value
    && chatSessionBootstrap.historyPhase.value !== 'idle'
    && sessionKey.value
  ) {
    void mountedExpert.load()
  }
})
watch(activeWorkspaceStatus, (status, previousStatus) => {
  if (
    (status !== 'ready' && status !== 'none')
    || previousStatus === status
    || pendingQueue.value.length === 0
  ) return
  schedulePendingDrainAfterTerminal()
  flushDeferredPendingDrain()
})

const sessionHasActiveWork = computed(() => (
  isStreaming.value
  || taskOwnership.hasAuthoritativeWork.value
  || acceptanceStopPending.value
  || acceptanceRecoveryPending.value
  || activeTaskGroups.value.size > 0
  || isCompactInFlightForCurrentSession()
  || ['queued', 'running', 'approval_pending'].includes(runStatus.value.status)
  || activePlanRun.value?.status === 'queued'
  || activePlanRun.value?.status === 'running'
  || pendingQueueOwnerContext.value?.sessionKey === sessionKey.value
))
const canStop = computed(() => (
  !taskOwnership.stopRequestedTaskId.value
  && !acceptanceStopPending.value
  && (acceptanceStopAvailable.value || (
    !isSessionHydrating.value
    && taskOwnership.hydrationResolved.value
    && (
      Boolean(taskOwnership.stopTargetTaskId.value)
      || activeStreamTaskId.value === PENDING_STREAM_TASK_ID
      || Boolean(
        activeStreamTaskId.value
        && ![
          FINISHED_STREAM_TASK_ID,
          STOPPED_STREAM_TASK_ID,
        ].includes(activeStreamTaskId.value),
      )
      || isCompactInFlightForCurrentSession()
      || activeTaskGroups.value.size > 0
      || activePlanRun.value?.status === 'queued'
      || activePlanRun.value?.status === 'running'
      || pendingQueueOwnerContext.value?.sessionKey === sessionKey.value
    )
  ))
))
const { showStop: showStableStop } = useStableStopControl({
  identity: () => deliveryIdentity.value ? JSON.stringify([
    deliveryIdentity.value, sessionKey.value, nativeAttachmentSession.value?.epoch ?? null,
  ]) : '',
  taskId: () => {
    const id = taskOwnership.stopTargetTaskId.value || activeStreamTaskId.value
    return [PENDING_STREAM_TASK_ID, FINISHED_STREAM_TASK_ID, STOPPED_STREAM_TASK_ID].includes(id) ? '' : id
  },
  canStop: () => canStop.value,
  hydrating: () => isSessionHydrating.value || !taskOwnership.hydrationResolved.value || !presentationMetadataReady.value,
  terminal: () => [FINISHED_STREAM_TASK_ID, STOPPED_STREAM_TASK_ID].includes(activeStreamTaskId.value),
})
const showCachedStop = computed(() => {
  const id = sessionViewCache.presentation.value?.stoppableTaskId
  const current = taskOwnership.stopTargetTaskId.value || activeStreamTaskId.value
  return Boolean(id && sessionViewCache.showingPreview.value
    && (isSessionHydrating.value || !taskOwnership.hydrationResolved.value || !presentationMetadataReady.value)
    && !taskOwnership.isSettled(id)
    && ![FINISHED_STREAM_TASK_ID, STOPPED_STREAM_TASK_ID].includes(current)
    && (!current || current === PENDING_STREAM_TASK_ID || current === id))
})
const runModeLocked = computed(
  () => preparingHostSession.value || isSessionHydrating.value
    || sessionHasActiveWork.value
    || activeRunModeLock.value !== null,
)

watch(sessionHasActiveWork, active => {
  if (active && activeRunModeLock.value === null) {
    activeRunModeLock.value = preferredRunMode.value
  } else if (!active && !isSessionHydrating.value) {
    activeRunModeLock.value = null
  }
}, { flush: 'sync' })

watch(sessionKey, () => {
  activeRunModeLock.value = null
})

const chatSessionRuntime = useChatSessionRuntime({
  sessionKey,
  messages,
  pendingSessionIntent,
  routerDecisionPending: pendingDecision,
  currentEpoch,
  lastStreamSeq,
  activeTaskGroups,
  taskOwnership,
  activeStreamTaskId,
  activeStreamSessionKey,
  acceptanceStopPending,
  aborted,
  lastHeaderRole,
  lastHeaderDay,
  usageAccum,
  usageModel,
  createSessionKey,
  persistSession,
  beginSessionResolution: activeProjectWorkspace.beginSessionVisit,
  cancelSessionBootstrap: (unsubscribe = true) => {
    // Retire draft-project work on the old socket before the next session's
    // coordinator can start, so its abort/reconnect cannot tear down B.
    draftProjectHydration.invalidate()
    cancelActiveProjectValidation()
    cancelSessionBootstrap(unsubscribe)
  },
  setSessionHandoffTarget,
  resumeSessionBootstrap,
  startSessionBootstrap,
  currentSessionBootstrap: chatSessionBootstrap.currentSessionBootstrap,
  loadCurrentSessionUsage,
  applySessionRunState,
  setCompactInFlight,
  hideCompactStatus,
  clearPendingQueue,
  switchPendingQueue,
  adoptPendingQueue,
  resetSavingsPopupCooldown,
  restoreWidgetState,
  resetStreamLiveTurnState,
  retireAttachments,
  resetInputHistory: () => resetComposerInputHistory(),
  resetSessionHistory: chatHistory.resetForSession,
  resetDraftComposer: () => {
    artifactImageLightbox.close()
    inputText.value = ''
    autoResizeTextarea()
  },
})
const {
  resetCurrentSessionAfterSlash,
  startDraftSession,
  switchToSession: switchRuntimeToSession,
  adoptResponseSession,
} = chatSessionRuntime
switchToPlanSession = switchToSession

async function switchToSession(nextSessionKey: string) {
  const outcome = await switchRuntimeToSession(nextSessionKey)
  if (outcome?.authoritative) {
    await handleAuthoritativeSessionSubscription(nextSessionKey)
  }
  return outcome
}

async function openReferencedSession(nextSessionKey: string) {
  if (chatViewDisposed || !nextSessionKey.trim()) return
  // A side host remains bound to its leased child. References navigate the
  // route-owned conversation instead of adopting a different execution owner.
  if (props.embedded) {
    await router.push({ path: '/chat', query: { session: nextSessionKey } })
    return
  }
  await switchToSession(nextSessionKey)
}

function projectAcceptedGoalMessage({
  objective,
  localPathReferences,
  clientMessageId,
  response,
}: GoalSetAcceptedPayload): void {
  // The callback may settle after a navigation. Never project one session's
  // accepted transcript row into another session.
  if (response.sessionKey !== sessionKey.value) return

  const messageId = String(
    response.userMessageId || response.goal?.sourceMessageId || '',
  ).trim()
  if (!messageId) {
    // Older/malformed responses cannot safely anchor a local row. Re-read the
    // authoritative transcript instead of inventing an identity.
    scheduleHistorySync()
    return
  }

  const taskId = String(response.taskId || '').trim()
  const createdAt = Number(response.goal?.createdAt)
  const timestamp: Message['ts'] = Number.isFinite(createdAt) && createdAt > 0
    ? createdAt
    : new Date().toISOString()
  let index = messages.value.findIndex(message => message.messageId === messageId)
  if (index < 0) {
    index = messages.value.findIndex(message => message.clientId === clientMessageId)
  }

  if (index >= 0) {
    const current = messages.value[index]!
    messages.value.splice(index, 1, {
      ...current,
      role: 'user',
      text: current.text || objective,
      ...(localPathReferences?.length ? { localPathReferences: [...localPathReferences] } : {}),
      ts: current.ts ?? timestamp,
      clientId: current.clientId || clientMessageId,
      messageId,
      ...(taskId ? { turnId: current.turnId || taskId } : {}),
    })
  } else {
    messages.value.push({
      role: 'user',
      text: objective,
      ...(localPathReferences?.length ? { localPathReferences: [...localPathReferences] } : {}),
      ts: timestamp,
      clientId: clientMessageId,
      messageId,
      ...(taskId ? { turnId: taskId } : {}),
    })
  }

  autoScroll.value = true
  scrollToBottom()
  scheduleHistorySync()
}

const chatGoals = useChatGoals({
  localPathReferences: localPaths,
  connectionEpoch: computed(() => gatewayAccess.subscriptionEpoch),
  connectionAvailable: () => gatewayAccess.isAvailable && gatewayAccess.isAuthenticated,
  goalCenter,
  goalContinuity,
  sessionKey,
  currentEpoch,
  streamGeneration,
  ensureSessionKey: async () => {
    // A goal needs a durable session before it can be registered. On the
    // new-chat landing the client already owns a provisional key, including
    // on the bare /chat route. The durable boundary is the pending intent,
    // not the route shape: ordinary first sends consume the same intent only
    // after their atomic acceptance. Materialize Goal sessions explicitly,
    // then switch and subscribe before goals.set.
    if (sessionKey.value && pendingSessionIntent.value !== 'new_chat') {
      return sessionKey.value
    }
    const sourceKey = sessionKey.value
    const sourceIntent = pendingSessionIntent.value
    const workspaceId = pendingWorkspaceId.value
    const draftInitialModel = newTaskModelSelection.value
    const draftInitialRoutingMode = initialRoutingMode.value ?? (draftInitialModel ? 'direct' : null)
    const created = await sessionLifecycle.create({
      agentId: agentIdFromSessionKey(sourceKey),
      kind: 'webchat',
      ...(workspaceId ? { workspaceId } : {}),
      ...(draftInitialModel ? { model: draftInitialModel.model, provider: draftInitialModel.provider } : {}),
    })
    const key = created.key.trim()
    if (!key) throw new Error('failed to create a session for the goal')
    // Creating the durable row may outlive this draft. Never let its completion
    // navigate the operator away from the session/project they chose meanwhile.
    if (
      sessionKey.value !== sourceKey
      || pendingSessionIntent.value !== sourceIntent
      || pendingWorkspaceId.value !== workspaceId
      || newTaskModelSelection.value !== draftInitialModel
    ) return ''
    if (draftInitialRoutingMode) {
      await sessionRouting.set({
        sessionKey: key,
        mode: draftInitialRoutingMode,
        expectedRevision: 0,
      })
      if (
        sessionKey.value !== sourceKey
        || pendingSessionIntent.value !== sourceIntent
        || pendingWorkspaceId.value !== workspaceId
        || newTaskModelSelection.value !== draftInitialModel
      ) return ''
    }
    if (workspaceId) freshTaskDraft.bindMaterializedProjectTask(key, workspaceId)
    await switchToSession(key)
    return key
  },
  ensureSubscribed: async key => {
    if (key !== sessionKey.value) return false
    if (livePhase.value === 'ready') return true
    const outcome = await subscribeSession()
    return outcome.authoritative
  },
  onSetAccepted: projectAcceptedGoalMessage,
  notify: message => pushToast(message, { tone: 'danger', duration: 6000 }),
})
applyGoalSnapshot = snapshot => { chatGoals.applyHydration(snapshot) }
const {
  draftArmed: goalDraftArmed,
  goal: currentGoalRun,
  activeGoal: activeGoalRun,
  lastGoal: lastGoalRun,
  busy: goalBusy,
  connectionTakeoverAvailable: goalConnectionTakeoverAvailable,
  reattaching: goalReattaching,
  elapsed: goalElapsed,
  lastGoalElapsed: goalLastElapsed,
  arm: armGoalMode,
  disarm: disarmGoalMode,
  startGoal,
  edit: editGoal,
  pause: pauseGoal,
  resume: resumeGoal,
  takeOverConnection: takeOverGoalConnection,
  clear: clearGoalMutation,
  status: goalStatus,
} = chatGoals

async function editGoalFromRibbon(
  objective: string,
  settle?: (accepted: boolean) => void,
) {
  let accepted = false
  try {
    accepted = await editGoal(objective)
    if (accepted) {
      pushToast(t('chat.goal.editNextTurn'), { tone: 'info', duration: 6000 })
    }
    return accepted
  } finally {
    settle?.(accepted)
  }
}

async function clearGoal(requestedGoal: GoalSnapshot | null = currentGoalRun.value) {
  const requestedSessionKey = sessionKey.value
  const currentAtRequest = currentGoalRun.value
  if (
    !requestedGoal
    || !currentAtRequest
    || goalBusy.value
    || requestedGoal.sessionKey !== requestedSessionKey
    || requestedGoal.goalId !== currentAtRequest.goalId
    || requestedGoal.sessionId !== currentAtRequest.sessionId
    || requestedGoal.epoch !== currentAtRequest.epoch
  ) return false
  const requestedGoalIdentity = {
    goalId: requestedGoal.goalId,
    sessionId: requestedGoal.sessionId,
    epoch: requestedGoal.epoch,
  }
  const approved = await confirm({
    title: t('chat.goal.removeConfirmTitle'),
    body: t('chat.goal.removeConfirmBody'),
    primaryLabel: t('chat.goal.removeConfirmPrimary'),
    primaryClass: 'btn--danger',
  })
  if (!approved) return false
  const current = currentGoalRun.value
  if (
    sessionKey.value !== requestedSessionKey
    || !current
    || current.goalId !== requestedGoalIdentity.goalId
    || current.sessionId !== requestedGoalIdentity.sessionId
    || current.epoch !== requestedGoalIdentity.epoch
  ) return false
  return clearGoalMutation()
}

// The transcript-tail outcome line only renders terminal goals; active and
// paused goals stay on the ribbon above the composer.
const goalOutcomeGoal = computed(() => lastGoalRun.value)
// Settlement follows transcript persistence in the terminal lifecycle, so a
// normal completed Goal binds directly to its final assistant row. If that row
// does not exist (for example, a legacy snapshot or failed final summary), keep
// the compatible transcript-tail outcome instead of hiding it indefinitely.
const goalOutcomeHasMessageAnchor = computed(() => (
  goalHasRenderedTerminalAnchor(goalOutcomeGoal.value, renderedMessages.value)
))

const sideChatCommand = useSideChatCommand({
  launcher: useSideChatLauncher(), inputText: composerText, sessionKey, revision: composerRevision,
  identity: () => gatewayAccess.deliveryIdentity,
  allowed: () => conversationSlashActionAllowed(conversationPolicy.value, 'workbench.openSideChat'),
  active: () => !chatViewDisposed && chatViewActive && !props.ownerBlocked,
  hasAttachments: () => pendingAttachments.value.length > 0 || selectedSkills.value.length > 0
    || localPaths.value.length > 0 || sendableAnnotationDraftIds.value.length > 0
    || Boolean(visualizeDraft.snapshot.value) || goalDraftArmed.value || Boolean(replanTarget.value),
  notify: message => pushToast(message, { duration: 6000 }), translate: key => t(key), resized: autoResizeTextarea,
})
const chatSlashCommands = useChatSlashCommands({
  catalogScope: () => JSON.stringify([gatewayAccess.deliveryIdentity, gatewayAccess.subscriptionEpoch]),
  sideChat: sideChatCommand,
  commandAllowed: command => conversationSlashActionAllowed(conversationPolicy.value, command.execution?.action || command.cmd),
  skillCatalog,
  selectedSkills,
  getCaret: () => composerRef.value?.getSelection().start ?? composerText.value.length,
  onSelectSkill: (skill, position) => { skillPositions.value = { ...skillPositions.value, [skill.instanceId]: position } },
  setCaret: (position) => { void nextTick(() => {
    composerRef.value?.focusTextarea()
    composerRef.value?.setSelectionRange(position, position)
  }) },
  manageSkill: (name) => { void router.push({ path: '/skills', query: { skill: name } }) },
  commandCatalog,
  usageReporting,
  sessionMaintenance,
  catalogCallOptions: optionalSessionReadOptions,
  inputText: composerText,
  submissionText: inputText,
  sessionKey,
  autoResizeTextarea,
  newSession: () => {
    freshTaskDraft.requestFreshTask('main')
    goToDraft({ agentId: 'main' })
  },
  resetCurrentSession: () => {
    sessionViewCache.invalidate(sessionKey.value)
    resetCurrentSessionAfterSlash()
    resetSessionArtifacts()
    chatPlans.reset()
    chatGoals.reset()
    // Reset retires both presentation barriers under the same route key.
    // Confirm the new incarnation instead of leaving live output gated by the
    // completed bootstrap of the discarded conversation.
    scheduleHistorySync()
    void retryLive()
  },
  beginManualCompactionRequest,
  notify: (message: string) => pushToast(message, { duration: 6000 }),
  activatePlanMode: activatePlanComposerMode,
  planModeAvailable: () => planUiAvailable.value,
  armGoal: activateGoalComposerMode,
  startGoal,
  goalStatus,
  goalEdit: editGoal,
  goalPause: pauseGoal,
  goalResume: resumeGoal,
  goalClear: clearGoal,
})
const {
  slashOpen,
  slashIdx,
  skillCandidates,
  skillPaletteItems,
  skillsLoading,
  skillsError,
  invalidateSkillCandidates,
  filteredSlashCmds,
  loadSlashCommands,
  loadSkillCandidates,
  handleSlashInput,
  closeSlashMenu,
  completeSlashCmd,
  activateSlashCmd,
  classifySlashCommand,
  executeSlashCommand,
  isPlanModeCommand,
} = chatSlashCommands

const browserUseAvailable = computed(() => browserUseSupported.value
  && skillCandidates.value.some(candidate => candidate.name === 'browser-use' && candidate.ready))

function prepareAddMenu() {
  closeSlashMenu()
  invalidateSkillCandidates()
  void loadSkillCandidates()
}

const composerSkillItems = computed(() => skillPaletteItems.value.map(item => (
  item.skill?.name === 'browser-use' && !browserUseSupported.value
    ? { ...item, skill: { ...item.skill, ready: false, reasonCode: 'tools_unavailable' as const } }
    : item
)))

async function selectComposerSkill(command: (typeof skillPaletteItems.value)[number]) {
  if (!command.skill || (command.skill.name === 'browser-use' && !browserUseSupported.value)) return
  const origin = sessionKey.value
  if (chatSlashCommands.selectPaletteSkill(command) && origin === sessionKey.value) {
    await nextTick()
    composerRef.value?.focusTextarea()
  }
}

async function selectBrowserUse() {
  if (!browserUseAvailable.value || browserUseSelectionPending.value) return
  const requestId = ++browserUseSelectionSequence
  const originSessionKey = sessionKey.value
  browserUseSelection.value = { sessionKey: originSessionKey, requestId }
  try {
    if (await chatSlashCommands.selectSkillByName('browser-use')
      && sessionKey.value === originSessionKey) {
      await nextTick()
      composerRef.value?.focusTextarea()
    }
  } finally {
    if (browserUseSelection.value?.requestId === requestId) browserUseSelection.value = null
  }
}
watch(sessionKey, current => {
  if (browserUseSelection.value?.sessionKey !== current) browserUseSelection.value = null
})
watch([sessionKey, gatewayConnectionState, () => activeWorkspace.value?.id], invalidateSkillCandidates)

watch([slashIdx, filteredSlashCmds], () => {
  slashMenuRef.value
    ?.querySelector<HTMLElement>('.chat-slash-item--active')
    ?.scrollIntoView?.({ block: 'nearest' })
}, { flush: 'post' })

useDocumentEvent('pointerdown', event => {
  if (!slashOpen.value) return
  const menu = slashMenuRef.value
  const path = typeof event.composedPath === 'function' ? event.composedPath() : []
  if (menu && (path.includes(menu) || (event.target instanceof Node && menu.contains(event.target)))) {
    return
  }
  closeSlashMenu()
}, true)

const chatComposerShortcuts = useChatComposerShortcuts({
  inputText,
  localPathReferences: localPaths,
  restoreInput,
  textareaText: composerText,
  getEditorSelection: () => composerRef.value?.getSelection() ?? null,
  composing,
  messages,
  pendingQueue,
  canQueueMore,
  slashOpen,
  slashIdx,
  filteredSlashCmds,
  isStreaming,
  autoResizeTextarea,
  handleSlashInput,
  closeSlashMenu,
  completeSlashCmd,
  activateSlashCmd,
  popPendingTail,
  enqueuePendingInput: async text => {
    const context = visualizeDraft.capture()
    if (visualizeDraft.snapshot.value && !context) return false
    const revision = composerRevision.value
    if (context && !await acceptsVisualizeContext(text, classifySlashCommand)) return false
    if (context && (!context.isCurrent() || composerRevision.value !== revision)) return false
    const resume = !isStopPending.value ? capturePendingAutoSendResume() : undefined
    const queued = await enqueuePendingInput(
      context ? context.message(text, t('visualize.contextAttached')) : text,
      undefined,
      context && text.trim().startsWith('/') && !text.trim().startsWith('//')
        ? { confirmedPlainText: true } : undefined,
    )
    if (queued) { context?.accepted(); resume?.() }
    return queued
  },
  sendCurrentInput: () => sendCurrentInput(),
  handleLongPaste: handleLongPastedInput,
  cancelMessageEdit: () => cancelEdit(),
})
const {
  onTextareaBeforeInput,
  onTextareaInput,
  onTextareaKeydown,
} = chatComposerShortcuts
resetComposerInputHistory = chatComposerShortcuts.resetInputHistory

const chatSend = useChatSend({
  durableDelivery,
  selectedSkills,
  localPathReferences: localPaths,
  restoreInput,
  consumeAcceptedDraft: draftPersistence.consumeAcceptedDraft,
  captureAttachmentDraftConsumption: chatAttachments.captureDraftConsumption,
  turnCommands: {
    send(request, options) {
      // Retire freshness at the delivery boundary, including unknown acceptance
      // receipts. A reconnect must retain that attempt's key.
      forgetFreshDraftSession(
        request.kind === 'new-turn' ? request.params.sessionKey : request.params.key,
      )
      if (conversationPolicy.value.kind === 'side' && request.kind === 'new-turn') {
        request = { ...request, params: { ...request.params,
          source: { ...request.params.source, noMemoryCapture: true },
        } }
      }
      return turnCommands.send(request, options)
    },
    cancel: (request, options) => turnCommands.cancel(request, options),
    steer: (request, options) => turnCommands.steer(request, options),
    lookupReceipt: (request, options) => turnCommands.lookupReceipt?.(request, options)
      || Promise.resolve({ status: 'unsupported' as const }),
    supportsReceiptLookup: () => turnCommands.supportsReceiptLookup?.() ?? false,
    supports: capability => turnCommands.supports(capability),
  },
  activeSteerCapability,
  inputText,
  commandText: composerText,
  messages,
  sessionKey,
  pendingQueueOwnerContext,
  hasPendingQueueWork: () => pendingQueue.value.length > 0,
  pausePendingAutoSend,
  capturePendingAutoSendResume,
  pendingInputWal,
  busySendMode,
  modelRoutingMode,
  modelRoutingSettingsBusy: modelRoutingMutationBusy,
  imageInputAdmission,
  initialRoutingMode,
  initialModel: newTaskModel.initialModel,
  initialProvider: newTaskModel.initialProvider,
  elevatedMode,
  runMode,
  pendingAttachments,
  composerRevision,
  pendingSessionIntent,
  pendingWorkspaceId,
  sendBlockedReason: effectiveSendBlockedReason,
  queuedSendBlockedReason,
  offlineQueueIdentity,
  deliveryIdentity,
  validateActiveProjectBeforeSend,
  acceptPendingWorkspaceBinding: activeProjectWorkspace.acceptPendingBinding,
  initialCollaborationMode,
  pendingForkBeforeMessageId,
  draftIds: sendableAnnotationDraftIds,
  idempotentReplayBlockedReason: liveSendBlockedReason,
  preparePromptAnnotationsForSend: async (ids, prepareOptions) => {
    if (!ids.every(id => annotationAllowed(artifactPromptAnnotationsStore.annotations[id]))) return false
    const prepared = await artifactPromptAnnotationsStore.prepareForSend(ids)
    return prepared && (prepareOptions?.isCurrent?.() ?? true)
  },
  promptAnnotationSnapshots: ids => artifactPromptAnnotationsStore.snapshotsForIds(
    ids.filter(id => annotationAllowed(artifactPromptAnnotationsStore.annotations[id])),
  ).filter(annotationAllowed),
  invalidatePromptAnnotations: snapshots => {
    try { artifactPromptAnnotationsStore.invalidateSnapshots(snapshots) }
    catch { pushToast(t('chat.promptAnnotations.updateFailed'), { tone: 'warn' }) }
  },
  acknowledgePromptAnnotations: (snapshots, acceptedSessionKey, requestSessionKey) => {
    let removedIds: string[]
    try {
      removedIds = artifactPromptAnnotationsStore.acknowledgeSent(snapshots)
    } catch {
      pushToast(t('chat.promptAnnotations.discardFailed'), { tone: 'warn' })
      return
    }
    notifyPageAnnotationsSent({
      draftIds: removedIds,
      sessionKey: acceptedSessionKey,
      requestSessionKey,
      documentId: snapshots[0]?.documentId,
    })
  },
  materializeDraftSession: key => {
    if (!isProvisionalDraftSession()) return
    const workspaceId = pendingWorkspaceId.value
    if (workspaceId) {
      freshTaskDraft.bindMaterializedProjectTask(key, workspaceId)
    }
    persistSession(key, { source: 'chatView.draftAccepted' })
    // Acceptance created the durable session. The replacement read lease must
    // no longer inherit the provisional intent still held by useChatSend.
    pendingSessionIntent.value = null
    // The provisional draft bootstrap can finish before the Gateway creates
    // the first durable session. Re-register immediately after acceptance so
    // buffered text, tool, and reasoning frames replay into the first turn.
    // Draft bootstrap skips durable history. Once the route is materialized,
    // the presentation barrier requires that first canonical history receipt
    // as well as the live snapshot, even when the session key is unchanged.
    const bootstrap = startSessionBootstrap({ includeHistory: true, force: true })
    void bootstrap.live.then(outcome => {
      if (outcome.authoritative && sessionKey.value === key) {
        // A provisional snapshot may have completed before the first send
        // materialized this same key. Re-read after the durable subscription
        // if its routing projection did not replace that draft snapshot.
        if (!chatSessionRouting.hasAuthoritativeSnapshot.value) void chatSessionRouting.load()
        void handleAuthoritativeSessionSubscription(key)
      }
    })
  },
  aborted,
  activeStreamTaskId,
  activeStreamSessionKey,
  taskOwnership,
  acceptanceStopPending,
  acceptanceRecoveryPending,
  acceptanceStopAvailable,
  durableStopPending,
  autoScroll,
  stream: chatStream,
  canStop: () => canStop.value,
  canStopKnownTask: () => !isSessionHydrating.value && taskOwnership.hydrationResolved.value,
  normalizeElevatedMode,
  adoptResponseSession: async (key, ownerRequestId) => {
    const sourceKey = sessionKey.value
    const optimisticTitle = draftHandoffSourceKey.value === sourceKey
      ? firstUserTitleForResponseHandoff(sourceKey)
      : ''
    const workspaceId = freshTaskDraft.materializedWorkspaceBySession.value[sourceKey]
      || boundWorkspaceId.value
    if (workspaceId && key !== sourceKey) {
      freshTaskDraft.bindMaterializedProjectTask(key, workspaceId)
      freshTaskDraft.forgetMaterializedProjectTask(sourceKey)
    }
    const adoption = await adoptResponseSession(key, ownerRequestId)
    if (optimisticTitle && key) {
      optimisticSessionTitle.value = { key, title: optimisticTitle }
    }
    if (draftHandoffSourceKey.value === sourceKey) draftHandoffSourceKey.value = null
    return adoption
  },
  recoverPendingQueueHandoff,
  failPendingQueueHandoff,
  scheduleHistorySync,
  schedulePendingDrainAfterTerminal,
  flushDeferredPendingDrain,
  bindActiveStreamTask: taskId => bindActiveStreamTask(taskId),
  isCompactInFlightForCurrentSession,
  hasPendingAttachmentWork,
  prepareAttachmentsForSend,
  enqueuePendingInput,
  enqueuePendingPayload,
  cancelDurablePendingItem: cancelDurableItem,
  enqueuePendingSteerAttempt,
  steerDelivery,
  restoreSteerIntoComposer: text => appendComposerText(text),
  popAllPendingIntoComposer,
  reconcileTaskOwnership: () => retrySessionMetadata(),
  classifySlashCommand,
  executeSlashCommand,
  isPlanModeCommand,
  resolveTurnCommand: chatSlashCommands.resolveTurnCommand,
  supportsTurnCommand: chatSlashCommands.supportsTurnCommand,
  closeSlashMenu,
  autoResizeTextarea,
  scrollToBottom,
})
const {
  onSend: dispatchCurrentInput,
  onStop,
  sendQueuedSteer,
  sendQueuedFollowup,
  sendUsageBarrierReplay: dispatchUsageBarrierReplay,
  recoverResponseHandoffs,
} = chatSend
sendUsageBarrierReplay = dispatchUsageBarrierReplay
sendRegeneratedInput = chatSend.sendRegeneratedInput
void recoverResponseHandoffs()
watch(
  [() => gatewayAccess.availability, sessionKey],
  ([state]) => {
    if (state === 'available') void recoverResponseHandoffs()
  },
)
async function onSend(
  sendOptions?: Parameters<typeof dispatchCurrentInput>[0],
): Promise<void> {
  if (!sendOptions?.bypassSlashCommand && parseSideChatCommand(composerText.value)) {
    await sideChatCommand.run(composerText.value)
    return
  }
  if (browserUseSelectionPending.value) return
  if (props.ownerBlocked) return
  if (props.embedded && !sessionKey.value) {
    if (preparingHostSession.value || !props.prepareSession || !composerHasSendContent.value) return
    preparingHostSession.value = true
    try {
      // Capture user-selected draft routing before bootstrap applies the
      // child's inherited settings. Creating the owner alone never sends.
      const mode = initialRoutingMode.value
      const model = newTaskModelSelection.value
      const key = await props.prepareSession()
      if (chatViewDisposed || !key) return
      // Keep the draft key (and its model/routing choice) until configuration
      // succeeds. The owner retains this child, so a failed CAS retries the
      // same session without adopting its inherited settings or sending.
      const isCurrentDraft = () => !chatViewDisposed && !props.ownerBlocked && !sessionKey.value
      if (sessionRouting && (mode || model)) {
        await configureWorkbenchSessionRouting(sessionRouting, key, mode ?? 'direct', model, isCurrentDraft)
      }
      if (!isCurrentDraft()) return
      sessionKey.value = key
      pendingSessionIntent.value = null
      activeProjectWorkspace.beginSessionResolution(key)
      const bootstrap = startSessionBootstrap({ includeHistory: true, force: true })
      const result = await bootstrap.live
      if (chatViewDisposed || sessionKey.value !== key || !result.authoritative || workspaceBindingMismatch.value) return
      if (sessionRouting && (mode || model)) {
        await chatSessionRouting.load()
      }
      await nextTick()
    } catch (error) {
      pushToast(error instanceof Error ? error.message : String(error), { tone: 'danger' })
      return
    } finally { preparingHostSession.value = false }
  }
  if (props.ownerBlocked || workspaceBindingMismatch.value) return
  if (pendingSessionIntent.value === 'new_chat') {
    draftHandoffSourceKey.value = sessionKey.value
  }
  if (pendingAutoSendSessionKey.value === sessionKey.value) {
    pendingAutoSend.value = ''
    pendingAutoSendSessionKey.value = ''
  }
  await dispatchCurrentInput(sendOptions)
}

// Both ordinary side typing and a slash-command hand-off use this view's one
// sender/receipt ledger. A retry keeps the same child and its recovered attempt.
const sideLaunchAccepted = new Set<string>()
const sideLaunchPending = new Map<string, Promise<boolean>>()
async function launchSideChat(request: SideChatLaunchRequest): Promise<boolean> {
  if (!props.embedded || props.workbenchOwnerSessionKey !== request.parentKey || !request.isCurrent()
    || chatViewDisposed || props.ownerBlocked) return false
  if (sideLaunchAccepted.has(request.requestId)) return true
  if (!request.text) {
    await nextTick()
    if (!request.isCurrent()) return false
    composerRef.value?.focusTextarea()
    return true
  }
  const pending = sideLaunchPending.get(request.requestId)
  if (pending) return pending
  const hasExtraDraftContent = () => pendingAttachments.value.length > 0 || selectedSkills.value.length > 0
    || localPaths.value.length > 0 || sendableAnnotationDraftIds.value.length > 0
    || Boolean(visualizeDraft.snapshot.value) || goalDraftArmed.value || Boolean(replanTarget.value)
  if (hasExtraDraftContent()) return false
  if (composerText.value && composerText.value !== request.text) return false
  composerText.value = request.text
  autoResizeTextarea()
  composerRef.value?.focusTextarea()
  // Restoring equivalent empty draft collections is not a user edit.
  // Track semantic draft changes here, permanently fencing even an
  // edit-then-undo, before the shared sender takes its own immutable snapshot.
  let childDraftChanged = false
  const stopDraftWatch = watch([composerText, hasExtraDraftContent], () => {
    if (composerText.value !== request.text || hasExtraDraftContent()) childDraftChanged = true
  }, { flush: 'sync' })
  const draftIsCurrent = () => request.isCurrent() && !childDraftChanged
    && composerText.value === request.text && !hasExtraDraftContent()
  const sending = (async () => {
    await nextTick()
    if (!draftIsCurrent()) return false
    await onSend({ bypassSlashCommand: true, cancelIfComposerChanged: true,
      preflightGuard: draftIsCurrent, preDispatchGuard: request.isCurrent,
      onDeliveryAccepted: () => { sideLaunchAccepted.add(request.requestId) } })
    return sideLaunchAccepted.has(request.requestId)
  })().finally(() => { stopDraftWatch(); sideLaunchPending.delete(request.requestId) })
  sideLaunchPending.set(request.requestId, sending)
  return sending
}
defineExpose({ launchSideChat })
sendCurrentInput = onSend

function flushPendingAutoSend(targetSessionKey: string): boolean {
  if (
    !pendingAutoSend.value
    || pendingAutoSendSessionKey.value !== targetSessionKey
    || sessionKey.value !== targetSessionKey
  ) {
    return false
  }
  const text = pendingAutoSend.value
  pendingAutoSend.value = ''
  pendingAutoSendSessionKey.value = ''
  // The handoff is no longer automatic once the user edits its prefill while
  // waiting for an authoritative reconnect.
  if (inputText.value !== text) return false
  sendComposerText(text)
  return true
}

async function handleAuthoritativeSessionSubscription(targetSessionKey: string): Promise<void> {
  if (chatViewActive && sessionKey.value === targetSessionKey) flushPendingAutoSend(targetSessionKey)
}

const sameTurnSteerAvailable = computed(() => (
  isStreaming.value
  && chatSend.supportsSameTurnSteer()
))

function steerUnavailableReasonMessage(reason: SteerUnavailableReason): string {
  switch (reason) {
    case 'gatewayUnsupported':
      return t('chat.pending.steerUnavailable.gatewayUnsupported')
    case 'ensemble':
      return t('chat.pending.steerUnavailable.ensemble')
    case 'taskType':
      return t('chat.pending.steerUnavailable.taskType')
    case 'queueOnly':
      return t('chat.pending.steerUnavailable.queueOnly')
    case 'noActiveTurn':
      return t('chat.pending.steerUnavailable.noActiveTurn')
    case 'turnClosing':
      return t('chat.pending.steerUnavailable.turnClosing')
    case 'capabilityPending':
      return t('chat.pending.steerUnavailable.capabilityPending')
    case 'taskMismatch':
      return t('chat.pending.steerUnavailable.taskMismatch')
    case 'textUnsupported':
      return t('chat.pending.steerUnavailable.textUnsupported')
    default:
      return t('chat.pending.steerUnavailable.generic')
  }
}

const sameTurnSteerUnavailableMessage = computed(() => {
  if (sameTurnSteerAvailable.value) return ''
  const reason = steerUnavailableReason({
    isStreaming: isStreaming.value,
    methodAvailable: turnCommands.supports('same-turn-steer'),
    modelRoutingMode: modelRoutingMode.value,
    capability: activeSteerCapability.value,
    activeTaskId: activeStreamTaskId.value,
  })
  return reason ? steerUnavailableReasonMessage(reason) : ''
})

const composerSameTurnSteerAvailable = computed(() => (
  sameTurnSteerAvailable.value
  && !isStopPending.value
  && pendingAttachments.value.length === 0
  && !pendingSessionIntent.value
  && !pendingForkBeforeMessageId.value
))
watch(composerSameTurnSteerAvailable, (available) => {
  if (!available && busySendMode.value === 'steer') {
    busySendMode.value = 'queue'
  }
})

async function onComposerSend() {
  if (parseSideChatCommand(composerText.value)) { await sideChatCommand.run(composerText.value); return }
  // All composer submission modes, including keyboard-driven plan revision,
  // share the same fail-closed delivery gate.
  if (composerSendBlockedMessage.value) {
    composerRef.value?.showSendBlockedHint()
    return
  }
  // Serialize session-routing and plan mutations before accepting another
  // composer turn, so the send cannot race either CAS update.
  if (modelRoutingMutationBusy.value || planModeBusy.value) return
  const returnToLiveOnAccepted = chatFind.captureAcceptedSend(jumpToLatest)
  // Goal draft mode: the composer text is the durable objective and the set
  // mutation atomically accepts its first ordinary user turn.
  if (goalDraftArmed.value) {
    const goalText = inputText.value.trim()
    if (!goalText) return
    const submittedRevision = composerRevision.value
    const started = await startGoal(goalText)
    if (!started) return
    returnToLiveOnAccepted()
    disarmGoalMode()
    if (composerRevision.value === submittedRevision) inputText.value = ''
    autoResizeTextarea()
    return
  }
  const target = replanTarget.value
  if (!target) {
    const context = visualizeDraft.capture()
    // A visible attachment must not silently disappear from the submitted request
    // during cached/read-only recovery. The normal Send gate owns the next retry.
    if (visualizeDraft.snapshot.value && !context) return
    const composer = inputText.value
    const submittedRevision = composerRevision.value
    // Only actual controls keep the attachment for a later question. Unknown
    // slash text and the // escape are ordinary messages in the existing sender.
    const withContext = context && await acceptsVisualizeContext(composer, classifySlashCommand)
    if (context && (!context.isCurrent() || composerRevision.value !== submittedRevision)) return
    void onSend({
      resumeQueueOnSuccess: !isStopPending.value,
      ...(withContext ? {
        composerText: composer, textOverride: context.message(composer, t('visualize.contextAttached')),
        consumeComposerOnQueue: true, cancelIfComposerChanged: true,
        preflightGuard: context.isCurrent,
        preDispatchGuard: context.isCurrent,
      } : {}),
      onAccepted: () => { if (withContext) context.accepted(); returnToLiveOnAccepted() },
    })
    return
  }
  const prompt = inputText.value.trim()
  if (!prompt) return
  const submittedRevision = composerRevision.value
  const accepted = await chatPlans.revise({ ...target, prompt })
  if (!accepted) return
  returnToLiveOnAccepted()
  if (composerRevision.value === submittedRevision) {
    inputText.value = ''
    autoResizeTextarea()
  }
}

sendCurrentInput = onComposerSend
sendAutomaticInput = () => {
  void onSend({ cancelIfComposerChanged: true })
}
dispatchQueuedItem = sendQueuedFollowup

function editPendingMessage(pendingUiId: string) {
  if (!editPendingItem(pendingUiId)) return
  nextTick(() => composerRef.value?.focusTextarea())
}

const pendingSteerClicks = new WeakSet<ChatPendingItem>()

async function sendPendingMessage(pendingUiId: string) {
  if (isStopPending.value || !canSendPendingFollowup.value) return
  const ownerSessionKey = sessionKey.value
  const preDispatchGuard = captureFollowupGuard(ownerSessionKey, true)
  const candidate = pendingQueue.value.find(item => item.pendingUiId === pendingUiId)
  if (!candidate || candidate.steerAttempt) return
  const item = beginPendingDelivery(pendingUiId)
  if (!item) return
  const returnToLiveOnAccepted = chatFind.captureAcceptedSend(jumpToLatest)
  let outcome: ChatSendOutcome = 'retryable_failure'
  try {
    outcome = await sendQueuedFollowup(item, ownerSessionKey, preDispatchGuard)
    if (outcome === 'accepted') returnToLiveOnAccepted()
  } finally {
    settlePendingDelivery(item, outcome)
  }
}

async function steerPendingMessage(pendingUiId: string) {
  if (isStopPending.value) return
  const candidate = pendingQueue.value.find(item => item.pendingUiId === pendingUiId)
  if (
    candidate?.steerAttempt
    && (
      candidate.steerAttempt.phase === 'submitting'
      || pendingSteerClicks.has(candidate)
    )
  ) return
  const item = candidate?.steerAttempt
    ? candidate
    : beginPendingDelivery(pendingUiId)
  if (!item) return
  if (candidate?.steerAttempt) pendingSteerClicks.add(candidate)

  const returnToLiveOnAccepted = chatFind.captureAcceptedSend(jumpToLatest)
  let outcome: ChatSendOutcome = 'retryable_failure'
  try {
    outcome = await sendQueuedSteer(item)
    if (outcome === 'accepted') returnToLiveOnAccepted()
  } finally {
    settlePendingDelivery(item, outcome)
    pendingSteerClicks.delete(item)
  }
}

const chatApprovals = useChatApprovals({
  conversationEvents: conversationSessionRuntime.events,
  clarificationSubmission,
  approvalCenter,
  gatewayAvailability: computed(() => gatewayAccess.availability),
  sessionKey,
  runStatus,
  stream: { appendInterruptFrame },
  interruptState,
  onSnapshotCount: count => { if (!props.embedded) appStore.setApprovalCount(count) },
})
const {
  pendingClarify,
  clarifySubmitted,
  clarifyBusy,
  clarifyError,
  resolveInterrupt,
  extendInterrupt,
  submitClarify,
  dismissClarify,
  applyUserInputBootstrap,
} = chatApprovals
applyPendingUserInputSnapshot = snapshot => {
  if (snapshot.deferredFields.includes('pendingUserInputs')) return
  applyUserInputBootstrap({
    sessionKey: snapshot.sessionKey,
    epoch: snapshot.epoch,
    streamSeq: snapshot.pendingUserInputsCursor?.currentStreamSeq,
    streamGeneration: snapshot.pendingUserInputsCursor?.streamGeneration,
    pendingUserInputs: [...snapshot.pendingUserInputs],
  })
}

const dockedPlanQuestionnaire = computed(() => (
  pendingClarify.value?.presentation === 'plan_questionnaire_v1'
    ? pendingClarify.value
    : null
))

function handlePlanQuestionnaireWheel(event: WheelEvent) {
  const thread = threadRef.value
  if (!thread) return
  // The questionnaire may own the gesture until it reaches an edge. Treat a
  // gesture that is handed off to the transcript as reader input before the
  // helper writes scrollTop; some engines emit that scroll event synchronously.
  const direction = getChatWheelDirection(
    {
      deltaX: event.deltaX,
      deltaY: event.deltaY,
      deltaMode: event.deltaMode,
      ctrlKey: event.ctrlKey,
      metaKey: event.metaKey,
      shiftKey: event.shiftKey,
      target: event.target,
      composedPath: () => event.composedPath(),
      defaultPrevented: false,
    },
    thread.clientHeight,
  )
  if (!direction) return
  cancelVirtualScroll()
  noteSessionScrollInput()
  interruptHistoryNavigationForReader()
  markThreadScrollIntent(direction)
  const forwarded = handoffPlanQuestionnaireWheel(event, thread)
  if (!forwarded) {
    clearPendingComposerScrollIntent()
    return
  }
  if (direction === 'up') pauseFollowingForUpwardIntent()
}

function onPlanQuestionnaireTouchStart(event: TouchEvent) {
  if (event.touches.length !== 1) {
    questionnaireTouch = null
    return
  }
  const touch = event.touches[0]
  if (!touch) return
  questionnaireTouch = {
    identifier: touch.identifier,
    x: touch.clientX,
    y: touch.clientY,
  }
}

function onPlanQuestionnaireTouchMove(event: TouchEvent) {
  const start = questionnaireTouch
  const thread = threadRef.value
  if (!start || !thread || event.touches.length !== 1) return
  const touch = Array.from(event.touches).find(item => item.identifier === start.identifier)
  if (!touch) return
  const deltaX = touch.clientX - start.x
  const deltaY = start.y - touch.clientY
  if (Math.abs(deltaY) <= 2 || Math.abs(deltaX) >= Math.abs(deltaY)) return
  const direction = deltaY > 0 ? 'up' : 'down'
  cancelVirtualScroll()
  noteSessionScrollInput()
  interruptHistoryNavigationForReader()
  // Mark before the helper writes scrollTop: the resulting scroll event is
  // synchronous in some engines and must be classified as a user handoff.
  markThreadScrollIntent(direction)
  const forwarded = handoffPlanQuestionnaireTouch(event, thread, start)
  if (!forwarded) {
    clearPendingComposerScrollIntent()
    return
  }
  if (direction === 'up') pauseFollowingForUpwardIntent()
}

function onPlanQuestionnaireTouchEnd() {
  questionnaireTouch = null
}

const liveSkillLoads = ref<Record<string, SkillLoadReceipt[]>>({})
watch(sessionKey, () => { liveSkillLoads.value = {} })
const rpcEventHandlers = useChatRpcEventHandlers({
  onSkillLoad: (receipt, turnId) => {
    liveSkillLoads.value[turnId] = mergeSkillLoad(liveSkillLoads.value[turnId] || [], receipt)
    if (receipt.status === 'failed') invalidateSkillCandidates()
  },
  onRecoveryRequired: () => { void recoverCurrentSession().catch(() => {}) },
  onTaskProgress: taskProgress.applyEvent,
  onTaskSettled: (taskId, epoch) => {
    chatPlans.noteTaskSettled(taskId, epoch)
    taskProgress.noteTaskSettled(taskId, epoch)
  },
  conversationRuntime,
  sessionKey,
  currentEpoch,
  lastStreamSeq,
  streamGeneration,
  observeStreamGeneration,
  activeTaskGroups,
  taskOwnership,
  activeStreamTaskId,
  aborted,
  messages,
  pendingQueue,
  steerDelivery,
  usageAccum,
  usageModel,
  stream: chatStream,
  onLiveToolResult: payload => workspacePreviewOpening.acceptLiveResult(payload),
  normalizeRunStatus,
  sessionRunStatus,
  applySessionRunState,
  queueRouterDecision,
  updateRouterExecutionModel,
  bindRouterDecisionToModelCall,
  appendEnsembleProgress,
  markEnsembleHandoff,
  flushPendingRouterDecision,
  clearPendingRouterDecision,
  handleRouterControlReplay,
  resetRouterReplayCursor,
  showCompactionToast: (payload, meta) => {
    // This callback runs only after the RPC consumer's cursor/owner fences.
    // Bind the receipt to this read, never to the cached snapshot's old lease.
    const key = sessionKey.value
    const authority = sessionReadLifecycle.current()
    const identity = deliveryIdentity.value
    return showCompactionToast(payload, {
      ...meta,
      onTerminal: receipt => sessionViewCache.reconcileCompactionTerminal(key, receipt, {
        identity, authority, epoch: typeof payload.epoch === 'number' ? payload.epoch : null,
      }),
    })
  },
  getCompactionPlacement: id => getCompactionPlacement(id) || undefined,
  showWarningToast: message => pushToast(message || t('chat.warning.default'), { tone: 'warn', duration: 5000 }),
  supportsTurnCommitted: () => gatewayAccess.turnCommittedEvents,
  scheduleHistorySync,
  schedulePendingDrainAfterTerminal,
  popAllPendingIntoComposer,
  restoreSteerIntoComposer: text => appendComposerText(text),
  saveWidgetState,
  onSessionSubscribed: () => {
    return handleAuthoritativeSessionSubscription(sessionKey.value)
  },
  handleSessionConnectionState: state =>
    handleSessionConnectionState(state, !isDraftRoute()),
  loadCurrentSessionUsage,
  refreshRunModePreference: refreshPostBootstrapMetadata,
})
bindActiveStreamTask = rpcEventHandlers.bindActiveStreamTask
restoreLiveTurnSnapshot = rpcEventHandlers.restoreLiveTurnSnapshot
const { attachTurnReasoning } = rpcEventHandlers

// The append-only turn log is the single live content projection. Only the
// total clock and accessible phase announcement live outside the transcript.
const liveTimelineItems = computed(() => stripBackgroundProcessNoticeTimeline(
  foldedTurn.value.timelineItems,
  foldedTurn.value.toolCalls,
  renderMarkdown,
))
const liveTimelineSplit = computed(() => splitLiveAssistantTimeline(liveTimelineItems.value, {
  keepToolTurnTextInActivity: true,
  toolInputPreviewOrder: Math.max(0, ...toolInputPreviews.value.map(preview => preview.activityOrder)),
  renderActivityMarkdown: renderMarkdown,
}))
const liveAnswerPart = computed<Extract<ChatPart, { type: 'text' }> | null>(() => {
  const candidate = liveTimelineSplit.value.answerItem
  if (!candidate) return null
  return {
    type: 'text',
    key: `${candidate.key}:answer-candidate`,
    html: candidate.html,
    rawText: candidate.rawText || '',
  }
})
const liveActivityTimelineItems = computed<ChatStreamTimelineItem[]>(() =>
  liveTimelineSplit.value.activityItems,
)
const liveActivityStatusHistory = computed(() => foldedTurn.value.statusHistory)
const liveActivityProjection = computed(() =>
  {
    // The shared activity tick advances both the current phase duration and
    // the stable turn-level header without requiring provider wire traffic.
    void streamPhaseElapsed.value
    return projectAssistantActivityTimeline(liveActivityTimelineItems.value, {
      lifecycle: liveAnswerPart.value ? 'answering' : 'working',
      statusHistory: liveActivityStatusHistory.value,
      endedAt: Date.now(),
    })
  },
)
const liveCurrentActivityTool = computed(() => liveActivityProjection.value.activityClusters.find(
  cluster => cluster.key === liveActivityProjection.value.currentClusterKey,
))
const liveActivityDisplayProjection = computed(() => toolInputPreviews.value.length ? {
  ...liveActivityProjection.value,
  statusSteps: liveActivityProjection.value.statusSteps.filter(step =>
    !(step.isCurrent && step.label.code === 'chat.activity.lifecycle.preparingToolCall')),
} : liveActivityProjection.value)
const liveCurrentActivityPhase = computed(() => [...liveActivityProjection.value.statusSteps].reverse().find(step => step.isCurrent))
const liveActivityWaiting = computed(() => !['queued', 'approval_pending'].includes(runStatus.value.status) && !liveCurrentActivityTool.value && liveCurrentActivityPhase.value?.providerRecovery?.phase === 'retry_wait')
function currentActivityLabel(announce = false): string {
  if (runStatus.value.status === 'queued') return String(t('chat.status.queued'))
  if (runStatus.value.status === 'approval_pending') return String(t('chat.status.approvalPending'))
  const phase = liveCurrentActivityPhase.value
  const label = liveCurrentActivityTool.value?.purpose || (phase && providerActivityLabel(phase, Date.now(), announce))
  const text = label ? String(t(label.code, label.params)) : String(t('chat.activity.lifecycle.working'))
  return !liveCurrentActivityTool.value && phase?.category === 'maintenance' && phase.providerRecovery
    ? `${t(phase.label.code, phase.label.params)} · ${text}` : text
}
const liveActivityPhaseLabel = computed(() => { void streamPhaseElapsed.value; return currentActivityLabel() })
const liveActivityPhaseAnnouncement = computed(() => liveActivityWaiting.value ? currentActivityLabel(true) : '')
const liveCurrentPhaseCode = computed(() => [...liveActivityProjection.value.statusSteps]
  .reverse()
  .find(step => step.isCurrent && step.category !== 'maintenance')
  ?.label.code)
const liveReasoningCollapseActive = computed(() =>
  liveCurrentPhaseCode.value === 'chat.activity.lifecycle.answering',
)
const {
  stateScope: liveToolStateScope,
} = useChatToolDisclosureScope({
  sessionKey,
  activeTaskId: activeStreamTaskId,
  isStreaming,
  messages,
  renderedMessages,
  migrateScope: migrateToolDisclosureScope,
})
// Elapsed readouts in the live turn round to whole seconds ("4s"), matching
// streamPhaseElapsed. The shared tool formatter
// (streamToolElapsedText, useChatStream.ts) emits tenths, so normalise its
// output here at the call site instead of changing the shared formatter —
// except sub-second finished tools, which keep their tenths so they never
// read as a nonsensical "0s".
function liveToolElapsedText(call: Pick<ChatToolCall, 'toolId'>): string {
  return streamToolElapsedText(call).replace(/^([1-9]\d*)\.\d+s$/, '$1s')
}
const liveArtifacts = computed(() => foldedTurn.value.artifacts)
const liveReasoningBlocks = computed<ReasoningBlock[]>(() =>
  foldedTurn.value.reasoningBlocks.filter(block => block.text),
)
const liveHasUnifiedActivityOrder = computed(() => canMergeAssistantActivityOrder(
  liveActivityProjection.value.statusSteps,
  liveReasoningBlocks.value,
  liveActivityTimelineItems.value,
))
// Keep the fallback count semantic for records without an elapsed duration.
const liveActivityStepCount = computed(() =>
  liveActivityProjection.value.activityClusters.length
    + liveActivityProjection.value.statusSteps.filter(isSemanticActivityStatusStep).length
    + liveReasoningBlocks.value.length,
)
const liveActivityFailureCount = computed(() =>
  liveActivityProjection.value.activityClusters.filter(cluster => cluster.isFailure).length,
)
const liveInterruptParts = computed(() => foldedTurn.value.parts.filter(
  (part): part is Extract<typeof part, { type: 'interrupt' }> => part.type === 'interrupt',
))
const livePendingInterruptParts = computed(() =>
  liveInterruptParts.value.filter(part => !part.resolution),
)

// Tool-start can survive an approval interrupt. Motion needs the live owner,
// not just that persisted per-call flag, to confirm execution is still active.
const liveActivityExecuting = computed(() =>
  isStreaming.value
  && runStatus.value.status === 'running'
  && !streamActivityStale.value
  && !isStopPending.value
  && livePendingInterruptParts.value.length === 0,
)

function captureLivePresentation(key = sessionKey.value) {
  // Departure capture runs before scoped owners reset, but the route key has
  // already changed. Retain the outgoing task's disclosure identity explicitly.
  const turnKey = String(JSON.parse(liveToolStateScope.value)[1])
  const liveVisualizeReceipts = visualizeReceipts(foldedTurn.value.toolCalls)
  return {
    visible: isStreaming.value && streamBubble.value && answerRevealOpen.value,
    liveActivityContinuityKey: assistantActivityContinuityKey(key, turnKey),
    liveToolStateScope: JSON.stringify([key, turnKey]),
    liveActivityExecuting: liveActivityExecuting.value,
    liveActivityStepCount: executionDockRun.value?.status === 'running' ? 0 : liveActivityStepCount.value,
    liveActivityFailureCount: liveActivityFailureCount.value,
    liveActivityPhaseLabel: liveActivityPhaseLabel.value,
    liveActivityPhaseAnnouncement: liveActivityPhaseAnnouncement.value,
    liveActivityWaiting: liveActivityWaiting.value,
    queued: runStatus.value.status === 'queued',
    streamTurnElapsed: streamTurnElapsed.value,
    streamActivityStale: streamActivityStale.value,
    liveHasUnifiedActivityOrder: liveHasUnifiedActivityOrder.value,
    liveActivityDisplayProjection: liveActivityDisplayProjection.value,
    liveActivityTimelineItems: liveActivityTimelineItems.value,
    liveReasoningBlocks: liveReasoningBlocks.value,
    liveReasoningCollapseActive: liveReasoningCollapseActive.value,
    toolInputPreviews: toolInputPreviews.value,
    liveAnswerPart: liveAnswerPart.value,
    liveVisualizeReceipts,
    liveVisualizePublications: { sessionKey: key, deliveryIdentity: deliveryIdentity.value, receipts: liveVisualizeReceipts },
    liveCurrentPhaseCode: liveCurrentPhaseCode.value,
    liveArtifacts: liveArtifacts.value,
    livePendingInterruptParts: livePendingInterruptParts.value,
    skillLoads: liveSkillLoads.value[activeStreamTaskId.value] || [],
    toolElapsed: Object.fromEntries(foldedTurn.value.toolCalls.map(call => [call.toolId, liveToolElapsedText(call)])),
  }
}

function captureSessionPresentation(key: string) {
  const taskId = taskOwnership.stopTargetTaskId.value || activeStreamTaskId.value
  const stoppableTaskId = (canStop.value || showStableStop.value)
    && ![PENDING_STREAM_TASK_ID, FINISHED_STREAM_TASK_ID, STOPPED_STREAM_TASK_ID].includes(taskId)
    ? taskId : ''
  return {
    live: captureLivePresentation(key),
    modelRoutingMode: modelRoutingMode.value,
    modelSelection: composerModelSelection.value,
    modelSelectionAvailable: composerModelSelectionAvailable.value,
    sessionModelName: sessionModelName.value,
    stoppableTaskId,
  }
}

function captureSessionViewport(retainedMessages: readonly ChatMessage[]) {
  const viewport = findOwnsViewport.value
    ? findPresentation.capturedViewport() : messageListRef.value?.captureViewport?.()
  if (!viewport?.anchor || viewport.followLiveEdge) return viewport
  const anchor = visibleRenderedMessages.value.find((message, index) => chatMessageKey(message, index) === viewport.anchor?.key)
  if (anchor?.sourceIndex !== undefined && anchor.sourceIndex < messages.value.length - retainedMessages.length) {
    // The bounded cache does not contain this older page. Treat it as a cold
    // return rather than applying its pixel offset to unrelated newer text.
    return undefined
  }
  return viewport
}

const presentedLive = computed(() => {
  const cached = sessionViewCache.presentation.value?.live
  if (cached) return { ...cached, liveActivityExecuting: false, liveActivityPhaseAnnouncement: '' }
  const current = captureLivePresentation()
  // Replayed content must not precede its historical user/context rows. Drafts
  // and already-installed sessions retain normal immediate streaming.
  return { ...current, visible: current.visible && (sessionViewCache.ready.value || isDraftSurface()) }
})
function presentedToolElapsedText(call: Pick<ChatToolCall, 'toolId'>): string {
  return presentedLive.value.toolElapsed[call.toolId] ?? ''
}

const visiblePendingInterruptKeys = computed(() => {
  const keys = new Set(livePendingInterruptParts.value.map(part => part.key))
  for (const message of renderedMessages.value) {
    for (const part of message.parts ?? []) {
      if (part.type === 'interrupt' && !part.resolution) keys.add(part.key)
    }
  }
  return [...keys]
})

async function focusPendingApprovalCard() {
  const request = appStore.approvalFocusRequest
  if (!request || request.sessionKey !== sessionKey.value) return
  const requestScrollEpoch = scrollEpoch.value

  await nextTick()
  if (
    appStore.approvalFocusRequest?.requestId !== request.requestId
    || request.sessionKey !== sessionKey.value
    || requestScrollEpoch !== scrollEpoch.value
  ) return

  const card = [...(threadRef.value?.querySelectorAll<HTMLElement>('[data-approval-id]') ?? [])]
    .find(element => element.dataset.approvalId === request.approvalId)
  if (!card) return

  const reduceMotion = typeof window !== 'undefined'
    && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  beginActiveThreadNavigation(!reduceMotion)
  card.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'center' })
  card.focus({ preventScroll: true })
  appStore.clearApprovalFocusRequest(request.requestId)
}

watch(
  [
    () => appStore.approvalFocusRequest?.requestId ?? 0,
    sessionKey,
    () => visiblePendingInterruptKeys.value.join('\u0000'),
  ],
  () => { void focusPendingApprovalCard() },
  { flush: 'post', immediate: true },
)

// Reuse the hidden live region; outcome text follows the confirmed run state.
const turnSettledAnnouncement = useChatTurnAnnouncement({ sessionKey, isStreaming, runStatus, t })

function preserveTerminalAnswerAnchor() {
  const container = threadRef.value
  if (!container || autoScroll.value) return
  const liveAnswer = container.querySelector<HTMLElement>('.live-answer')
  const elementAnchor = captureElementScrollAnchor(container, liveAnswer)
  const textAnchor = captureVisibleTextScrollAnchor(container, liveAnswer)
  if (!elementAnchor && !textAnchor) return

  const ownerSessionKey = sessionKey.value
  const ownerScrollEpoch = scrollEpoch.value
  const releaseVirtualizer = messageListRef.value?.beginScrollHandoff()
  const guard = createScrollHandoffGuard(container)
  const previousRows = Array.from(
    container.querySelectorAll<HTMLElement>('.chat-message-list__row'),
  )
  const previousLastRow = previousRows[previousRows.length - 1] ?? null
  let frameCount = 0
  const finish = () => {
    guard.dispose()
    releaseVirtualizer?.()
  }
  const restore = () => {
    if (
      sessionKey.value !== ownerSessionKey
      || scrollEpoch.value !== ownerScrollEpoch
      || isStreaming.value
      || autoScroll.value
      || threadRef.value !== container
      || guard.isCancelled()
      || guard.positionChangedBeyondTolerance()
    ) {
      finish()
      return
    }
    const rows = Array.from(
      container.querySelectorAll<HTMLElement>('.chat-message-list__row'),
    )
    const lastRow = rows[rows.length - 1] ?? null
    const replacement = lastRow && lastRow !== previousLastRow
      ? lastRow.querySelector<HTMLElement>('.assistant-answer, .msg-ai-text')
      : null
    const restored = restoreTextScrollAnchor(textAnchor, replacement)
      || restoreElementScrollAnchor(elementAnchor, replacement)
    if (restored) guard.acceptCurrentPosition()
    frameCount += 1
    // The terminal row, variable-height cache, and Markdown decorators settle
    // on adjacent frames. Re-apply the same visual offset after each phase;
    // user intent or a new stream/session cancels the handoff above.
    if (frameCount < 3 && (!restored || frameCount < 2)) {
      window.requestAnimationFrame(restore)
    } else {
      finish()
    }
  }
  void nextTick(() => window.requestAnimationFrame(restore))
}

watch([sessionKey, isStreaming], ([key, streaming], [previousKey, wasStreaming]) => {
  if (key === previousKey && wasStreaming && !streaming) {
    preserveTerminalAnswerAnchor()
  }
}, { flush: 'pre' })

// Soft content-silence watchdog: after the high negotiated threshold, surface
// a neutral long-running notice. Backend-deadline-owned Ensemble phases remain
// suppressed, while the hard idle timer continues to mean no events at all.
const stallWatchdog = useChatStallWatchdog({ isStreaming, streamIdleGraceMs: streamIdleTimeoutMs })
const { stallActive, stallSeconds } = stallWatchdog

const chatRpcSubscriptions = useChatRpcSubscriptions({
  // The private v4 adapter emits one semantic message. Feed that projection to
  // both business consumers without exposing protocol names in the view.
  onEvent: (message, consumption) => {
    if (consumption && !consumption.isCurrent()) throw new Error('Conversation consumer was superseded.')
    if (message.kind === 'conversation' && message.event.kind === 'known' && message.event.semanticKind !== 'cron-result') {
      stallWatchdog.noteEvent(message.event.semanticKind, message.event.payload)
    } else if (message.kind === 'approval') {
      stallWatchdog.noteEvent(
        message.action === 'requested' ? 'approval-requested' : 'approval-resolved',
        message.payload,
      )
    }
    const previousEpoch = currentEpoch.value
    const result = rpcEventHandlers.consumeConversationEvent(message)
    if (currentEpoch.value !== previousEpoch) {
      const viewGeneration = sessionViewCache.generation.value
      sessionViewCache.observeEpoch(sessionKey.value, currentEpoch.value)
      if (viewGeneration !== sessionViewCache.generation.value) {
        presentationMetadataReady.value = false
        scheduleHistorySync()
        void retryLive()
      }
    }
    return result
  },
  onRecoveryRequired: recoverCurrentSession,
  onConnectionState: rpcEventHandlers.handlers.onConnectionState,
}, {
  getSessionKey: () => sessionKey.value,
  runtime: conversationSessionRuntime,
})

const sessionRecoveries = new WeakMap<NonNullable<ReturnType<typeof sessionReadLifecycle.current>>, Promise<boolean>>()
function recoverCurrentSession(scope?: { readonly keys: readonly string[], readonly global: boolean }): Promise<boolean> {
  if (scope && (scope.global || scope.keys.length === 0 || scope.keys.some(key => key !== sessionKey.value))) {
    return Promise.resolve(false)
  }
  const key = sessionKey.value
  const lease = sessionReadLifecycle.current()
  if (!lease) return Promise.resolve(false)
  const prior = sessionRecoveries.get(lease)
  if (prior) return prior
  const pending = retryLive(false).then(result => {
    if (key !== sessionKey.value || sessionReadLifecycle.current() !== lease) return false
    return sessionRecoverySucceeded(result)
  })
  const observed = pending.finally(() => {
    if (sessionRecoveries.get(lease) === observed) sessionRecoveries.delete(lease)
  })
  sessionRecoveries.set(lease, observed)
  return observed
}

// Session switches drop the previous session's stall tracking entirely.
watch(sessionKey, () => {
  stallWatchdog.reset()
})
watch([sessionKey, deliveryIdentity], ([key, scope]) => {
  activateAssistantActivitySession(key, scope, activityOwner)
}, { flush: 'sync', immediate: true })

// Keep event delivery fenced to the visible logical session. The hub swaps
// only its handle; the shared WebSocket and diagnostic listeners stay alive.
watch(sessionKey, key => chatRpcSubscriptions.setSessionKey(key))

function sendComposerText(text: string) {
  const next = String(text || '')
  if (!next) return
  if (inputText.value.trim() || pendingAttachments.value.length > 0) {
    const context = pendingQueueOwnerContext.value
    const owner = context?.sessionKey === sessionKey.value
      ? { ownerRequestId: context.ownerRequestId }
      : undefined
    const queued = enqueuePendingPayload({
      text: next,
      attachments: [],
      intent: null,
    }, owner)
    if (!queued) {
      pushToast(t('chat.toast.queueFull'), { tone: 'info' })
      return
    }
    if (!isStreaming.value && !isCompactInFlightForCurrentSession()) {
      schedulePendingDrainAfterTerminal()
      flushDeferredPendingDrain()
    }
    return
  }
  inputText.value = next
  autoResizeTextarea()
  if (composerSendBlockedMessage.value) {
    composerRef.value?.focusTextarea()
    return
  }
  void sendCurrentInput()
}

// History syncs replace the messages array; rows carry reasoning text but
// not the measured thinking duration — re-attach this session's records.
watch(messages, () => attachTurnReasoning())

// Unsubscribers
let unsubs: (() => void)[] = []
let chatViewDisposed = false
let composerDockResizeObserver: ResizeObserver | null = null
let composerDockSettleFrame: number | null = null
let lastComposerDockHeight = -1

function cancelVirtualScroll() {
  messageListRef.value?.cancelScroll()
}

/* ── Computed ──────────────────────────────────────────────────────── */

const isNewChatLanding = computed(() => {
  // Only the draft route (/chat/new — bare /chat redirects here) shows the
  // "new chat" landing. Without this gate, switching between existing
  // conversations briefly cleared `messages` and flashed the landing, because
  // the empty-thread moment of a session load looked identical to a new draft.
  return isDraftRoute() &&
    messages.value.length === 0 &&
    !isStreaming.value &&
    pendingQueue.value.length === 0 &&
    !compactStatus.value.visible
})

watch(isNewChatLanding, resetComposerRetraction, { flush: 'sync' })
watch(isNewChatLanding, landing => {
  if (landing && sessionScrollSwitching) {
    scheduleInitialSessionPin(scrollEpoch.value)
  }
}, { flush: 'post' })

const historyRecoveryState = computed(() => {
  if (historyState.value.sessionMissing) return null
  return resolveChatHistoryRecoveryState({
    isDraftLanding: isNewChatLanding.value,
    initialHistoryStatus: historyState.value.initialLoadStatus,
    retrying: historyState.value.retrying,
    recoveryError: historyState.value.recoveryError,
  })
})

const visibleHistoryRecoveryState = computed(() => (
  visibleChatHistoryRecoveryState(historyRecoveryState.value)
))

const liveRecoveryState = computed(() => {
  if (historyState.value.sessionMissing) return null
  if (livePhase.value === 'degraded') return 'live-degraded' as const
  if (livePhase.value === 'connecting') {
    return 'live-connecting' as const
  }
  return null
})

const recoveryNoticeState = computed(() => historyState.value.sessionMissing
  ? 'session-missing' as const
  : liveRecoveryState.value ?? visibleHistoryRecoveryState.value)
const recoveryNoticeVisible = useChatRecoveryNotice(
  recoveryNoticeState,
  computed(() => gatewayAccess.isRuntimeStarting),
  computed(() => gatewayAccess.connectionBlocked === true),
)

const showConfirmedEmptySession = computed(() => shouldShowConfirmedEmptySession({
  isDraftLanding: isNewChatLanding.value,
  isStreaming: isStreaming.value,
  messageCount: messages.value.length,
  initialHistoryStatus: historyState.value.initialLoadStatus,
}))

const showTemporaryConversationEmpty = computed(() => conversationPolicy.value.kind === 'side'
  && !props.ownerBlocked && !forkTransition.value && !preparingHostSession.value
  && messages.value.length === 0 && !isStreaming.value && pendingQueue.value.length === 0
  && (!sessionKey.value || showConfirmedEmptySession.value))

const composerPlaceholder = computed(() => {
  if (dockedPlanQuestionnaire.value) return t('chat.clarify.answerPlanQuestionnaire')
  if (replanActive.value) return t('chat.plan.revisePromptPlaceholder')
  if (goalDraftArmed.value) return t('chat.goal.placeholder')
  if (collaboration.value.mode === 'plan') return t('chat.planMode.placeholder')
  if (isNewChatLanding.value) return t('chat.placeholderLanding')
  return isCompactViewport.value ? t('chat.placeholderCompact') : t('chat.placeholder')
})

const hasSendContent = computed(() => {
  return inputText.value.trim().length > 0
    || pendingAttachments.value.some(isSendableAttachment)
    || sendableAnnotationDraftIds.value.length > 0
})
const composerHasSendContent = computed(() =>
  replanActive.value ? inputText.value.trim().length > 0 : hasSendContent.value,
)

// A mixed-version gateway may know plans.setMode but not the atomic first-send
// contract. Hide Plan rather than claim a read-only turn that would run Default.
const planUiAvailable = computed(() =>
  conversationPolicy.value.plan && planCenter.available('mode'),
)
const planPresentationAvailable = computed(() =>
  !shareMode.value && !forkTransition.value && planCenter.available('presentation'),
)
const goalUiAvailable = computed(() => conversationPolicy.value.goal && goalCenter.available('goal-mode'))
const goalComposerExisting = computed(() => (
  currentGoalRun.value !== null
  && !goalStatusIsTerminal(currentGoalRun.value.status)
))
const planCardPendingAction = computed<PlanCardAction | null>(() => {
  const action = planActionPending.value
  if (action === 'revise') return 'replan'
  return action === 'implement-current' || action === 'implement-new' || action === 'replan'
    ? action
    : null
})
const planActionsDisabled = computed(() =>
  isStreaming.value
  || planModeBusy.value
  || Boolean(liveSendBlockedReason.value)
  || planActionPending.value !== null
  || activePlanRun.value?.status === 'queued'
  || activePlanRun.value?.status === 'running',
)
const PLAN_RUN_TERMINAL_HOLD_MS = 2000
const executionDockRun = ref<PlanRunSnapshot | null>(null)
const composerStopsPlanRun = computed(() =>
  executionDockRun.value?.status === 'queued'
  || executionDockRun.value?.status === 'running',
)
let executionDockHideTimer: ReturnType<typeof setTimeout> | null = null

function clearExecutionDockHideTimer() {
  if (executionDockHideTimer === null) return
  clearTimeout(executionDockHideTimer)
  executionDockHideTimer = null
}

function syncExecutionDockRun() {
  const run = activePlanRun.value
  clearExecutionDockHideTimer()
  if (!run) {
    executionDockRun.value = null
    return
  }
  if (['queued', 'running', 'paused', 'blocked'].includes(run.status)) {
    executionDockRun.value = run
    return
  }
  if (executionDockRun.value?.runId !== run.runId) {
    executionDockRun.value = null
    return
  }
  executionDockRun.value = run
  executionDockHideTimer = setTimeout(() => {
    if (executionDockRun.value?.runId === run.runId) {
      executionDockRun.value = null
    }
    executionDockHideTimer = null
  }, PLAN_RUN_TERMINAL_HOLD_MS)
}

watch(
  () => [
    activePlanRun.value?.runId,
    activePlanRun.value?.status,
    activePlanRun.value?.stateRevision,
  ],
  syncExecutionDockRun,
  { immediate: true },
)
const currentPlanInHistory = computed(() => {
  const revisionId = currentPlan.value?.revisionId
  if (!revisionId) return false
  return renderedMessages.value.some(message =>
    message.planRevisions?.some(plan => plan.revisionId === revisionId),
  )
})

const landingSuggestionsHidden = computed(() => landingPrefilled.value)
const landingSuggestionsDisabled = computed(() => shouldDisableLandingSuggestions({
  landingPrefilled: landingPrefilled.value,
  composerText: inputText.value,
  attachmentCount: pendingAttachments.value.length,
}))

const queuedImageSendBlockedMessage = computed(() => {
  if (modelRoutingMutationBusy.value) {
    return t('chat.composer.routingUpdateImageBlocked')
  }
  if (imageInputAdmission.value !== 'blocked') return ''
  return imageInputAdmissionReason.value === 'ensemble_mode_unsupported'
    ? t('chat.composer.ensembleImageUnsupported')
    : t('chat.composer.imageInputUnsupported')
})

const modelImageSendBlockedMessage = computed(() => {
  return hasModelInputImageAttachment(pendingAttachments.value)
    ? queuedImageSendBlockedMessage.value
    : ''
})

function projectStatusMessage(status: string): string {
  switch (status) {
    case 'resolving':
      return t('workspaces.activeProjectResolving')
    case 'unavailable':
      return t('workspaces.activeProjectUnavailable')
    case 'removed':
      return t('workspaces.activeProjectRemoved')
    case 'unknown':
    case 'error':
      return t('workspaces.activeProjectBlocksSending')
    default:
      return ''
  }
}

const activeProjectStatusMessage = computed(() => projectStatusMessage(activeWorkspacePresentationStatus.value))

const activeProjectComposerBlockMessage = computed(() => {
  switch (activeWorkspaceStatus.value) {
    case 'resolving':
    case 'unavailable':
    case 'removed':
      // The stable presentation can be ready while session metadata is being
      // checked. Admission must use operation status, never its visible copy.
      return projectStatusMessage(activeWorkspaceStatus.value)
    default:
      return ''
  }
})

const composerSendBlockedMessage = computed(() =>
  (browserUseSelectionPending.value ? t('chat.skillPalette.loading') : '')
  || (forkTransition.value
    ? t(
        forkTransition.value.phase === 'error'
          ? 'chat.forkOpenFailed'
          : forkTransition.value.phase === 'creating'
            ? 'chat.forkCreating'
            : forkTransition.value.phase === 'returning'
              ? 'chat.forkReturning'
              : 'chat.forkOpening',
      )
    : '')
  || modelImageSendBlockedMessage.value
  || (offlineQueueIdentity.value ? null : effectiveSendBlockedReason.value)
  || (offlineQueueIdentity.value ? '' : activeProjectComposerBlockMessage.value),
)

const composerSendBlockedTooltip = computed(() => {
  // Preserve the blocking priority above. Project, annotation and fork UI
  // already explain their own state; only otherwise silent gates need a hint.
  if (browserUseSelectionPending.value || forkTransition.value) return false
  if (modelImageSendBlockedMessage.value) return true
  if (offlineQueueIdentity.value || projectBindingBusy.value) return false
  if (deliveryBlockedReason.value) return true
  if (promptAnnotationSendBlockedReason.value) return false
  return Boolean(newTaskModelSendBlockedReason.value)
})

const sendButtonTitle = computed(() => {
  if (replanActive.value) return t('chat.plan.reviseSend')
  if (composerSendBlockedMessage.value) return composerSendBlockedMessage.value
  if (isCompactInFlightForCurrentSession()) return t('chat.sendQueuesUntilCompaction')
  if (isStreaming.value) {
    return busySendMode.value === 'steer' && composerSameTurnSteerAvailable.value
      ? t('chat.sendSteers')
      : t('chat.sendQueues')
  }
  return t('chat.send')
})

function implementCurrentPlan(target: PlanCardActionTarget) {
  if (liveSendBlockedReason.value) return
  void chatPlans.implement(target, false)
}

function implementPlanInNewTask(target: PlanCardActionTarget) {
  if (liveSendBlockedReason.value) return
  void chatPlans.implement(target, true)
}

function beginPlanRevision(target: PlanCardActionTarget) {
  if (pendingAttachments.value.length > 0) {
    pushToast(t('chat.plan.attachmentsUnavailable'), { tone: 'warn' })
    return
  }
  chatPlans.beginReplan(target)
}

function cancelPlanRevision() {
  chatPlans.cancelReplan()
}

function cancelActivePlanRun() {
  void chatPlans.cancelRun()
}

function focusComposerAfterPlanRun() {
  composerRef.value?.focusTextarea()
}

function onComposerStop() {
  const run = executionDockRun.value
  if (run && (run.status === 'queued' || run.status === 'running')) {
    void chatPlans.cancelRun()
    return
  }
  onStop()
}

async function activatePlanComposerMode(): Promise<boolean> {
  const accepted = await chatPlans.setMode('plan')
  if (accepted) disarmGoalMode()
  return accepted
}

async function activateGoalComposerMode(): Promise<boolean> {
  if (
    !goalUiAvailable.value
    || goalComposerExisting.value
    || goalBusy.value
    || planModeBusy.value
    || replanActive.value
  ) return false
  if (collaboration.value.mode === 'plan') {
    const accepted = await chatPlans.setMode('default')
    if (!accepted) return false
  }
  armGoalMode()
  return true
}

function setCollaborationMode(mode: CollaborationMode) {
  if (mode === 'plan') {
    void activatePlanComposerMode()
    return
  }
  void chatPlans.setMode(mode)
}

const sessionTitles = useChatSessionTitles()
function chatHeaderTitleLabels() {
  return {
    newChat: t('chat.newChat'),
    chatWithSuffix: (suffix: string) => t('chat.chatWithSuffix', { suffix }),
  }
}

function firstUserTitleForResponseHandoff(sourceKey: string): string {
  const title = resolveChatHeaderTitle(
    sourceKey,
    {},
    messages.value,
    stripTimePrefix,
    chatHeaderTitleLabels(),
  )
  const suffix = sourceKey.split(':').pop() || ''
  const genericTitles = new Set([
    t('chat.newChat'),
    t('chat.chatWithSuffix', { suffix }),
  ])
  return genericTitles.has(title) ? '' : title
}

const currentChatTitle = computed(() => resolveChatHeaderTitle(
  sessionKey.value,
  sessionTitles.value,
  messages.value,
  stripTimePrefix,
  chatHeaderTitleLabels(),
))

const chatMarkdownExport = useChatMarkdownExport({
  sessionIdentity: messageActionSessionIdentity,
  readMessageText,
  messages: renderedMessages,
  currentTitle: currentChatTitle,
  aiGeneratedLabel,
})
const { exportMarkdown } = chatMarkdownExport

const shareableMessageCount = computed(() => renderedMessages.value.filter(isShareableChatMessage).length)
const selectedShareCount = computed(() => selectedShareMessageIds.value.size)

/* ── Helpers ───────────────────────────────────────────────────────── */

function reportRunModePersistenceError(cause: unknown): void {
  const detail = cause instanceof Error ? cause.message : String(cause)
  console.warn('Failed to persist sandbox run mode:', detail)
  pushToast(detail, { tone: 'danger' })
}

async function persistComposerRunMode(mode: SandboxRunMode): Promise<void> {
  if (props.embedded) {
    props.draftStorage?.setItem('conversation.run-mode', mode)
    localRunMode.value = mode
  }
  else await setGlobalRunMode(mode)
  void sandboxSetupRecovery.refresh()
}

async function setComposerRunMode(mode: SandboxRunMode): Promise<void> {
  if (runModeLocked.value) return
  sandboxSetupStore.noteRunModeSelection(mode)
  const action = composerRunModeSelectionAction(
    mode,
    sandboxSetupStatus.value,
    composerSafeSetupAvailable.value,
    sandboxSetupRecovery.resolved.value,
    sandboxSetupRecovery.available.value,
  )
  if (action === 'ignore') return
  if (action === 'setup') {
    sandboxSetupStore.resetOutcome()
    composerSandboxSetupOpen.value = true
    return
  }
  try {
    await persistComposerRunMode(mode)
  } catch (cause) {
    reportRunModePersistenceError(cause)
  }
}

function cancelComposerSandboxSetup(): void {
  if (sandboxSetupPending.value) return
  composerSandboxSetupOpen.value = false
}

async function confirmComposerSandboxSetup(): Promise<void> {
  if (sandboxSetupPending.value) return
  const ready = await sandboxSetupStore.startSafeSetup({ repairIdentity: sandboxIdentityRepairRequired.value })
  if (sandboxSetupOutcome.value !== 'in_progress') composerSandboxSetupOpen.value = false
  await sandboxSetupRecovery.refresh()
  if (ready) {
    await refreshRunModePreference()
  }
}

function runComposerSandboxSetupInBackground(): void {
  composerSandboxSetupOpen.value = false
}

let manualSelectionOperation = 0
let rememberedManualSelectionOperation = 0

async function applyManualComposerSelection(
  mode: ModelRoutingMode,
  apply: () => Promise<boolean>,
  expectedModel?: NewTaskModelSelection | null,
) {
  const operation = ++manualSelectionOperation
  const key = sessionKey.value
  const epoch = gatewayAccess.subscriptionEpoch
  const wasDraft = isProvisionalDraftSession()
  // Reserve the choice order before the RPC, across all views sharing storage.
  const token = await lastManualChatSelection.beginSelection()
  if (operation !== manualSelectionOperation || key !== sessionKey.value
    || epoch !== gatewayAccess.subscriptionEpoch || wasDraft !== isProvisionalDraftSession()) return
  const updated = await apply()
  // Only an applied picker action can update the next-chat preference. An
  // async response must not capture another session or a later picker action.
  if (!updated || operation < rememberedManualSelectionOperation || key !== sessionKey.value
    || epoch !== gatewayAccess.subscriptionEpoch || wasDraft !== isProvisionalDraftSession()
    || modelRoutingMode.value !== mode) return
  const model = composerModelSelection.value
  if (expectedModel !== undefined && (model?.model !== expectedModel?.model
    || model?.provider !== expectedModel?.provider)) return
  rememberedManualSelectionOperation = operation
  await lastManualChatSelection.remember({
    mode,
    model: mode === 'off' && model?.provider
      ? { model: model.model, provider: model.provider } : null,
  }, token)
}

async function setComposerSessionRoutingMode(mode: ModelRoutingMode) {
  if (preparingHostSession.value || goalBusy.value) return
  await applyManualComposerSelection(mode, () => newTaskModel.selectRoutingMode(mode, chatSessionRouting.setMode))
}

async function setComposerModel(selection: NewTaskModelSelection | null) {
  if (goalBusy.value || composerModelDisabledReason.value === 'busy') return
  const target = selection ? { ...selection } : null
  await applyManualComposerSelection('off', () => isProvisionalDraftSession()
    ? newTaskModel.selectWithRouting(target, chatSessionRouting.setMode)
    : chatSessionRouting.setModel(target), target)
}

async function refreshComposerModels() {
  await Promise.allSettled([
    newTaskModel.refresh(), loadFeatureToggles(), chatSessionModel.refresh(),
    chatSessionRouting.load(),
  ])
}

function openComposerModelSettings() {
  void router.push('/settings/modelStrategy').catch(() => {})
}

// A suggestion chip is an explicit task choice. Route it through the same
// composer-backed send path as every other message so routing, attachments,
// optimistic state, and recovery behavior stay identical.
function applyLandingSuggestion(text: string) {
  if (landingSuggestionsDisabled.value) return
  sendComposerText(text)
}

function visualizeConversationEnabled(key: string) {
  return Boolean(key && key === sessionKey.value && gatewayAccess.isAvailable && !shareMode.value
    && !sessionViewCache.showingPreview.value && sessionViewCache.ready.value
    && !isSessionHydrating.value && taskOwnership.hydrationResolved.value
    && !forkTransition.value && !goalDraftArmed.value && !replanActive.value && !dockedPlanQuestionnaire.value)
}
watch([goalDraftArmed, replanActive, dockedPlanQuestionnaire], ([goal, replan, questionnaire]) => {
  if (goal || replan || questionnaire) visualizeDraft.clear()
})
provide(VISUALIZE_CONVERSATION_KEY, {
  enabled: visualizeConversationEnabled,
  attach(key, receipt, context) {
    const attached = visualizeDraft.attach(key, receipt, context)
    if (!attached) return false
    if (!composerText.value.trim() && attached.suggestedPrompt) appendComposerText(attached.suggestedPrompt)
    expandComposer()
    nextTick(() => composerRef.value?.focusTextarea())
    return true
  },
  draft(key, receipt, text) {
    if (!visualizeConversationEnabled(key)) return false
    const draft = `${receipt.name}\n${text.slice(0, 4000)}`
    // Idempotent while the exact block is still in this session's composer.
    // Clearing/sending it permits another explicit request, even after remount.
    const presented = localPathPresentation(draft).text.trim()
    if (!composerText.value.includes(presented)) appendComposerText(draft)
    expandComposer()
    nextTick(() => {
      if (visualizeConversationEnabled(key)) composerRef.value?.focusTextarea()
    })
    return true
  },
})

function appendComposerText(text: string, paths?: readonly string[]) {
  const presentation = localPathPresentation(String(text || '').trim(), paths)
  const next = presentation.text.trim()
  if (!next && !presentation.paths.length) return
  if (next) composerText.value = composerText.value.trim()
    ? `${composerText.value.trimEnd()}\n${next}` : next
  if (presentation.paths.length) appendLocalPaths(presentation.paths.join('\n'))
  autoResizeTextarea()
  composerRef.value?.focusTextarea()
}

const localPathPicker = useLocalPathPicker({
  available: () => platform.id === 'desktop' && gatewayAccess.isLocalOwner && gatewayAccess.isAvailable
    // This existing profile identity is obtained from main's owned-child binding, not owner role/localhost.
    && Boolean(attachmentDraftIdentity.value) && typeof platform.files.chooseLocalFilePaths === 'function',
  scope: () => [sessionKey.value, pendingSessionIntent.value, pendingForkBeforeMessageId.value,
    deliveryIdentity.value, gatewayConnectionState.value, gatewayAccess.subscriptionEpoch,
    attachmentDraftIdentity.value, pendingWorkspaceId.value, boundWorkspaceId.value,
    activeWorkspace.value?.id, landingAgentId.value, draftAgentId(), runMode.value, composerRevision.value,
    chatSend.sendPending.value, replanActive.value, Boolean(dockedPlanQuestionnaire.value),
    Boolean(forkTransition.value), historyState.value.sessionMissing, router.currentRoute.value.fullPath],
  getBinding: () => platform.gateway.getAttachmentBinding?.() ?? Promise.resolve(null),
  choosePaths: request => platform.files.chooseLocalFilePaths!(request),
  nativeDropAvailable: () => platform.id === 'desktop' && gatewayAccess.isLocalOwner && gatewayAccess.isAvailable
    && typeof platform.files.resolveNativeFilePath === 'function',
  resolveNativeFilePath: async file => {
    // A Desktop bridge alone does not identify the Gateway that will execute
    // the path. Require the non-secret owned-child binding, without requiring
    // a durable session/workspace binding for the first message.
    const binding = await platform.gateway.getAttachmentBinding?.()
    if (!binding || typeof platform.files.resolveNativeFilePath !== 'function') return null
    return platform.files.resolveNativeFilePath(file)
  },
  text: () => inputText.value,
  append: text => {
    appendLocalPaths(text)
    composerRef.value?.focusTextarea()
  },
  onError: kind => pushToast(t(kind === 'too-long'
    ? 'chat.localPathTextTooLong'
    : kind === 'too-many' ? 'chat.localPathTooMany' : 'chat.localPathSelectionFailed'),
    { tone: 'warn' }),
})

function onVoiceInput() {
  void toggleVoiceInput(appendComposerText)
}

// When voice isn't configured the mic button routes here instead of recording:
// tell the user what's missing and take them straight to the audio settings.
function onVoiceSetup() {
  pushToast(t('chat.toast.voiceSetupNeeded'), { tone: 'info' })
  router.push('/settings/capabilities').catch(() => {})
}

function normalizeRunStatus(status: string): ChatRunStatusState {
  const value = String(status || '').toLowerCase()
  if (value === 'abandoned') return 'interrupted'
  if (value === 'killed') return 'cancelled'
  if (['succeeded', 'success', 'complete'].includes(value)) return 'idle'
  if (CHAT_RUN_STATUS_VALUES.includes(value as ChatRunStatusState)) return value as ChatRunStatusState
  return 'idle'
}

function runStatusLabelText(status: ChatRunStatusState, source?: ChatRunStatusSource | null): string {
  if (status === 'cancelled' || status === 'interrupted') {
    return sessionRunStatusLabelText(status, source || undefined)
  }
  const labels: Record<string, string> = {
    queued: t('chat.status.queued'),
    running: t('chat.status.running'),
    approval_pending: t('chat.status.approvalPending'),
    interrupted: t('chat.status.interrupted'),
    failed: t('chat.status.failed'),
    timeout: t('chat.status.timeout'),
    cancelled: t('chat.status.cancelled'),
    idle: t('chat.status.idle'),
  }
  return labels[status] || t('chat.status.idle')
}

function sessionRunStatus(source: ChatRunStatusSource | null | undefined): ChatRunStatus {
  const stateSource = source || {}
  const active = stateSource.active_task || stateSource.activeTask || null
  const last = stateSource.last_task || stateSource.lastTask || null
  const activeStatus = active ? normalizeRunStatus(active.status || '') : ''
  let status = normalizeRunStatus(stateSource.run_status || stateSource.runStatus || active?.status || last?.status || '')
  if (active && (activeStatus === 'queued' || activeStatus === 'running' || activeStatus === 'approval_pending')) status = activeStatus
  const task = active || last || null
  return { status, label: runStatusLabelText(status, stateSource), task }
}

/* ── Subagent ──────────────────────────────────────────────────────── */

function isSubagentCompletionMessage(role: string, text: string, options?: ChatMessage): boolean {
  if (role !== 'system' || !text) return false
  if (options?.provenanceSourceTool === 'subagent_completion') return true
  try {
    const parsed = JSON.parse(text)
    return parsed && parsed.type === 'subagent_completion'
  } catch { return false }
}

function subagentSummary(text: string): string {
  try {
    const parsed = JSON.parse(text)
    return t('chat.subagentPrefix') + (parsed.child_session_key || parsed.session_key || 'completion')
  } catch { return t('chat.subagentCompletion') }
}

function subagentBody(text: string): string {
  try {
    const parsed = JSON.parse(text)
    return JSON.stringify(parsed, null, 2)
  } catch { return text }
}

/* ── Artifacts ─────────────────────────────────────────────────────── */

function previewImageAttachment(attachment: DisplayAttachment, attachments: readonly DisplayAttachment[], preview?: AttachmentImagePreviewSource) {
  artifactImageLightbox.openAttachments({
    attachment,
    navigationAttachments: attachments,
    attachmentPreview: preview,
    sessionKey: sessionKey.value,
    ownerSessionKey: workbenchOwnerKey.value,
  })
}

function previewPendingImage(attachment: Attachment) {
  artifactImageLightbox.openAttachments({
    attachment: normalizeDisplayAttachment(attachment),
    navigationAttachments: pendingAttachments.value.map(attachment => normalizeDisplayAttachment(attachment)),
    // Drafts have a provisional runtime key before a session exists in the URL.
    // Keep local previews owned by the visible route used by App's dialog guard.
    sessionKey: readSessionFromUrl(),
    ownerSessionKey: props.workbenchOwnerSessionKey || readSessionFromUrl(),
  })
}

async function downloadAttachment(attachment: DisplayAttachment): Promise<boolean> {
  const result = await artifactWorkbench.content.fetchAttachment(attachment, {
    sessionKey: sessionKey.value,
  })
  if (!result.ok) {
    if (result.status > 0) {
      pushToast(t('chat.toast.downloadFailedHttp', { status: result.status }), { tone: 'danger' })
    } else {
      pushToast(t('chat.toast.downloadFailed'), { tone: 'danger' })
    }
    return false
  }
  downloadBlob(result.blob, result.filename)
  return true
}

let workbenchPreviewRequest = 0
watch([sessionKey, currentEpoch, deliveryIdentity, () => gatewayAccess.subscriptionEpoch], () => {
  // Returning to the same values does not revive a request from the old owner.
  workbenchPreviewRequest += 1
}, { flush: 'sync' })

function beginWorkbenchPreviewRequest(): () => boolean {
  const key = sessionKey.value
  const epoch = currentEpoch.value
  const identity = deliveryIdentity.value
  const subscriptionEpoch = gatewayAccess.subscriptionEpoch
  const request = ++workbenchPreviewRequest
  return () => !chatViewDisposed && chatViewActive && sessionKey.value === key
    && currentEpoch.value === epoch && deliveryIdentity.value === identity
    && gatewayAccess.subscriptionEpoch === subscriptionEpoch && request === workbenchPreviewRequest
}

async function attachmentWorkbenchResource(
  attachment: DisplayAttachment,
  key: string,
  isCurrent: () => boolean,
): Promise<WorkbenchResource | null> {
  if (!workbenchResourcesEnabled.value || !workbenchEnabled.value) return null
  if (!attachment.attachmentId || !key || !isCurrent()) return null
  const ref = {
    type: 'attachment' as const,
    attachmentId: attachment.attachmentId,
    id: attachment.attachmentId,
  }
  let resource = workbenchResourcesStore.find(key, ref)
  if (!resource) {
    await workbenchResourcesStore.load(key, true)
    if (!isCurrent()) return null
    resource = workbenchResourcesStore.find(key, ref)
  }
  if (resource) {
    resource = await workbenchResourcesStore.resolve(key, ref) || resource
    if (!isCurrent()) return null
  }
  if (!resource) {
    pushToast(t('workbench.resources.actionFailed'), { tone: 'danger' })
  }
  return resource
}

async function previewAttachmentResource(attachment: DisplayAttachment) {
  const key = sessionKey.value
  const isCurrent = beginWorkbenchPreviewRequest()
  if (!isCurrent()) return
  try {
    const resource = await attachmentWorkbenchResource(attachment, key, isCurrent)
    if (!resource || !isCurrent()) return
    const current = await workbenchResourcesStore.openCurrent(key, resource)
    if (!isCurrent()) return
    if (current?.disposition === 'document') {
      const artifact = await prepareCurrentDocumentPreview(current.resource, key, artifactDocumentsStore, isCurrent)
      if (!artifact || !isCurrent()) return
      openWorkbenchItemExplicit(artifactPreviewItemForExplicitOpen({
        artifact,
        initialSection: 'preview',
        nativeHtml: Boolean(
          platform.capabilities.hasNativeWorkbenchSurfaces
          && platform.workbench.native,
        ),
        previewLeaseEligible: true,
        resourceIdentity: workbenchResourceKey(current.resource.resource),
        sessionKey: key,
      }))
      return
    }
    if (!current && resource.resource.type === 'document') {
      const artifact = await prepareCurrentDocumentPreview(resource, key, artifactDocumentsStore, isCurrent)
      if (!artifact || !isCurrent()) return
      openWorkbenchItemExplicit(artifactPreviewItemForExplicitOpen({
        artifact,
        initialSection: 'preview',
        nativeHtml: Boolean(
          platform.capabilities.hasNativeWorkbenchSurfaces
          && platform.workbench.native,
        ),
        previewLeaseEligible: true,
        resourceIdentity: workbenchResourceKey(resource.resource),
        sessionKey: key,
      }))
      return
    }
    if (
      !current
      && resource.resource.type !== 'document'
      && resource.capabilities.edit
      && resource.sha256
    ) {
      const imported = await workbenchResourcesStore.importDocument(
        key,
        resource,
      )
      if (!isCurrent()) return
      const artifact = artifactPayloadFromRevision(imported.revision)
      artifact.documentId = imported.document.documentId
      artifact.revisionId = imported.revision.revisionId
      openWorkbenchItemExplicit(artifactPreviewItemForExplicitOpen({
        artifact,
        initialSection: 'preview',
        nativeHtml: Boolean(
          platform.capabilities.hasNativeWorkbenchSurfaces
          && platform.workbench.native,
        ),
        previewLeaseEligible: true,
        resourceIdentity: `document:${imported.document.documentId}`,
        sessionKey: key,
      }))
      return
    }
    const readonlyResource = current?.resource || resource
    if (!readonlyResource.capabilities.preview) {
      pushToast(t(workbenchResourceUnavailableReasonKey(
        current?.reasonCode || workbenchResourceActionReasonCode(
          readonlyResource.capabilities,
          'preview',
        ),
      )), { tone: 'warn' })
      return
    }
    const preview = await workbenchResourcesStore.preview(
      key,
      readonlyResource.resource,
    )
    if (!preview || !isCurrent()) return
    const preparedResource = resourceFromPreparedPreview(preview)
    openWorkbenchItemExplicit(artifactPreviewItemForExplicitOpen({
      artifact: artifactPayloadFromWorkbenchResource(preparedResource),
      initialSection: 'preview',
      nativeHtml: false,
      preparedPreview: preview.preview,
      previewLeaseEligible: false,
      resourceIdentity: workbenchResourceKey(readonlyResource.resource),
      sessionKey: key,
    }))
  } catch (error) {
    if (!isCurrent()) return
    const classified = classifyArtifactProductError(error)
    const translated = t(classified.messageKey)
    pushToast(
      translated === classified.messageKey ? classified.fallbackMessage : translated,
      { tone: 'danger', duration: 9000 },
    )
  }
}

async function editAttachmentResource(attachment: DisplayAttachment) {
  // Compatibility event for older message renderers. The visible UI exposes a
  // single Open action, and both paths resolve the same logical file.
  await previewAttachmentResource(attachment)
}

async function downloadArtifact(artifact: ArtifactPayload) {
  // A published delivery is an immutable snapshot. Document-head downloads
  // are separate workbench actions and must not change what this chat card
  // resolves to after later edits.
  try {
    const target = artifact.source === 'workspace-preview' ? artifact : fixedArtifactTarget(artifact)
    const result = await artifactWorkbench.content.fetchArtifact(target, {
      sessionKey: sessionKey.value,
    })
    if (!result.ok) {
      pushToast(t('chat.toast.downloadFailedHttp', { status: result.status }), { tone: 'danger' })
      return
    }
    downloadBlob(result.blob, artifact.name || 'artifact')
  } catch (err) {
    console.warn('Download failed:', err)
    pushToast(t('chat.toast.downloadFailed'), { tone: 'danger' })
  }
}

function artifactUsesDocumentWorkbench(artifact: ArtifactPayload): boolean {
  return artifactUsesWorkbenchPreview(artifact) || isOfficeArtifact(artifact)
}

const sessionWorkbenchArtifacts = computed(() =>
  sessionArtifacts.value.filter(artifactUsesDocumentWorkbench),
)

const workbenchResourceSnapshot = computed(() => workbenchResourcesStore.snapshot(sessionKey.value))
const headerDeliverableCount = computed(() => {
  if (!workbenchEnabled.value || !workbenchResourcesEnabled.value) {
    return sessionArtifacts.value.length
  }
  const snapshot = workbenchResourceSnapshot.value
  return snapshot.loaded && snapshot.available
    ? canonicalWorkbenchResources(snapshot.resources).length
    : sessionArtifacts.value.length
})
const attachmentWorkbenchResources = computed<ReadonlyMap<string, WorkbenchResource>>(() => (
  new Map(
    workbenchResourceSnapshot.value.resources
      .filter(resource => resource.resource.type === 'attachment')
      .map(resource => [workbenchResourceRefId(resource.resource), resource]),
  )
))
const deliverablesOpen = ref(false)

function focusHeaderAction(
  action: 'deliverables' | 'share' | 'copy-session-link',
) {
  void nextTick(() => chatRouteHeaderRegistration.focusAction(action))
}

async function openDeliverables() {
  if (headerDeliverableCount.value === 0) return
  const resourceSessionKey = sessionKey.value
  const visibleOwnerKey = workbenchOwnerKey.value
  acknowledgeDeliverableUpdate()
  if (
    workbenchEnabled.value
    && workbenchResourcesEnabled.value
    && sessionKey.value
  ) {
    try {
      const snapshot = await workbenchResourcesStore.load(resourceSessionKey)
      if (chatViewDisposed || sessionKey.value !== resourceSessionKey || workbenchOwnerKey.value !== visibleOwnerKey) return
      const resources = workbenchResourcesStore.navigationResources(resourceSessionKey)
      if (snapshot.available && resources.length > 0) {
        const item = createResourceCollectionWorkbenchItem({
          resources,
          sessionKey: resourceSessionKey,
          title: t('workbench.resources.title'),
        })
        item.scope = { type: 'session', id: visibleOwnerKey }
        openWorkbenchItemExplicit(item)
        return
      }
    } catch {
      // Mixed-version or reconnect fallback keeps the existing deliverables flow available.
    }
  }
  if (chatViewDisposed || sessionKey.value !== resourceSessionKey || workbenchOwnerKey.value !== visibleOwnerKey) return
  const allArtifactsUseWorkbench = sessionWorkbenchArtifacts.value.length
    === sessionArtifacts.value.length
  if (workbenchEnabled.value && allArtifactsUseWorkbench) {
    const recentPreview = workbenchStore.findMostRecentItem(item => {
      if (
        item.kind !== 'artifact-preview'
        || item.scope.type !== 'session'
        || item.scope.id !== workbenchOwnerKey.value
        || item.payload.sessionKey !== sessionKey.value
      ) return false
      const artifact = artifactFromWorkbenchItem(item)
      if (!artifact) return false
      return artifactUsesDocumentWorkbench(artifact)
    })
    if (recentPreview) {
      workbenchStore.activateItem(recentPreview.id)
      workbenchStore.setExpanded(true)
      workbenchStore.requestReveal()
      return
    }

    for (let index = sessionWorkbenchArtifacts.value.length - 1; index >= 0; index -= 1) {
      const artifact = sessionWorkbenchArtifacts.value[index]
      if (!artifact) continue
      openArtifact(artifact)
      return
    }
  }
  deliverablesOpen.value = true
}

function focusInlineDeliverable(artifact: ArtifactPayload): boolean {
  const reduceMotion = typeof window !== 'undefined'
    && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const card = findArtifactCard(threadRef.value, artifact)
  if (!card) return false
  beginActiveThreadNavigation(!reduceMotion)
  return focusArtifactInTranscript(
    threadRef.value,
    artifact,
    reduceMotion ? 'auto' : 'smooth',
  )
}

let workbenchArtifactInventoryFingerprint = ''

watch(sessionArtifacts, artifacts => {
  if (!sessionKey.value) return
  const nextInventoryFingerprint = [
    sessionKey.value,
    ...artifacts.map(artifact => String(
      artifact.id || artifact.key || artifact.download_url || artifact.name || '',
    )),
  ].join('\u0000')
  if (
    nextInventoryFingerprint !== workbenchArtifactInventoryFingerprint
    && workbenchResourcesEnabled.value
    && workbenchEnabled.value
  ) {
    workbenchArtifactInventoryFingerprint = nextInventoryFingerprint
    void workbenchResourcesStore.load(sessionKey.value, true).catch(() => undefined)
  }
  artifactImageLightbox.updateNavigation(artifacts, sessionKey.value)
  if (!workbenchEnabled.value) return
  for (const item of workbenchStore.items) {
    if (
      item.kind !== 'artifact-preview'
      || item.scope.type !== 'session'
      || item.scope.id !== workbenchOwnerKey.value
      || item.payload.sessionKey !== sessionKey.value
    ) continue
    const artifact = artifactFromWorkbenchItem(item)
    if (!artifact) continue
    // Inventory refresh changes navigation only. Preserve the child's resource
    // authority, parent visibility, prepared preview and explicit section request.
    workbenchStore.updateItem({
      ...item,
      payload: { ...item.payload, navigationArtifacts: [...artifacts] },
    })
  }
})

function openLegacyArtifactWorkbench(
  artifact: ArtifactPayload,
  initialSection: 'preview' | 'source' = 'preview',
): boolean {
  return openWorkbenchItemExplicit(artifactPreviewItemForExplicitOpen({
    artifact,
    initialSection,
    navigationArtifacts: sessionArtifacts.value,
    nativeHtml: Boolean(
      platform.capabilities.hasNativeWorkbenchSurfaces
      && platform.workbench.native,
    ),
    sessionKey: sessionKey.value,
    ...(artifact.id ? { resourceIdentity: `deliverable:${artifact.id}` } : {}),
  }))
}

async function openDeliverableWorkbenchResource(artifact: ArtifactPayload) {
  const key = sessionKey.value
  const isCurrent = beginWorkbenchPreviewRequest()
  if (!isCurrent()) return
  const artifactId = typeof artifact.id === 'string' ? artifact.id.trim() : ''
  const documentId = typeof artifact.documentId === 'string'
    ? artifact.documentId.trim()
    : typeof artifact.document_id === 'string' ? artifact.document_id.trim() : ''
  try {
    const historical = artifact.workbenchOpenIntent === 'history'
    if (!historical && artifact.source === 'workspace-preview') {
      await openWorkspacePreviewExplicit(
        documentId || { artifactId }, key,
        typeof artifact.previewPagePath === 'string' ? artifact.previewPagePath : undefined,
      )
      return
    }
    if (!artifactId || !key) {
      openLegacyArtifactWorkbench(artifact)
      return
    }
    const ref = createWorkbenchResourceRef('deliverable', artifactId)
    const resource = historical
      ? await workbenchResourcesStore.resolve(key, ref)
      : await resolveCurrentDocumentResource(
          (session, resource) => workbenchResourcesStore.resolveFresh(session, resource, isCurrent), key, ref, isCurrent)
    if (!isCurrent()) return
    if (!resource) {
      openLegacyArtifactWorkbench(artifact)
      return
    }
    if (!resource.capabilities.preview) {
      pushToast(t(workbenchResourceUnavailableReasonKey(
        workbenchResourceActionReasonCode(resource.capabilities, 'preview'),
      )), { tone: 'warn' })
      return
    }
    // Discovery follows existing Document lineage without importing a copy.
    // Explicit history retains the immutable delivery and its own tab.
    const previewArtifact = historical ? artifactPayloadFromWorkbenchResource(resource)
      : await prepareCurrentDocumentPreview(resource, key, artifactDocumentsStore, isCurrent)
    if (!isCurrent() || !previewArtifact) return
    openWorkbenchItemExplicit(artifactPreviewItemForExplicitOpen({
      artifact: previewArtifact,
      historical,
      navigationArtifacts: sessionArtifacts.value,
      nativeHtml: Boolean(platform.capabilities.hasNativeWorkbenchSurfaces && platform.workbench.native),
      resourceIdentity: workbenchResourceKey(resource.resource),
      sessionKey: key,
    }))
  } catch (error) {
    if (!isCurrent()) return
    const classified = classifyArtifactProductError(error)
    const translated = t(classified.messageKey)
    pushToast(translated === classified.messageKey ? classified.fallbackMessage : translated,
      { tone: 'danger', duration: 9000 })
  }
}

async function resolveWorkspacePreviewResource(key: string, documentId: string) {
  if (!attachmentWorkbenchPreviewEnabled.value) return null
  const ref = createWorkbenchResourceRef('document', documentId)
  return workbenchResourcesStore.resolve(key, ref)
}

const workspacePreviewOpening = useWorkspacePreviewOpening({
  sessionKey,
  currentEpoch,
  beginRequest: beginWorkbenchPreviewRequest,
  enabled: attachmentWorkbenchPreviewEnabled,
  getArtifact: (key, artifactId) => artifactWorkbench.artifacts.get(key, artifactId),
  resolve: (key, resource) => workbenchResourcesStore.resolve(key, resource),
  openCurrent: (key, resource) => workbenchResourcesStore.openCurrent(key, resource),
  prepareCurrent: (current, key, isCurrent) => prepareCurrentDocumentPreview(current.resource, key, artifactDocumentsStore, isCurrent),
  show: (current, key, previewPagePath) => {
    const artifact = artifactPayloadFromRevision(current.revision)
    artifact.documentId = current.document.documentId
    artifact.revisionId = current.revision.revisionId
    artifact.sourcePath = current.resource.sourcePath
    if (previewPagePath) artifact.previewPagePath = previewPagePath
    const item = artifactPreviewItemForExplicitOpen({
      artifact,
      initialSection: 'preview',
      navigationArtifacts: sessionArtifacts.value,
      nativeHtml: Boolean(platform.capabilities.hasNativeWorkbenchSurfaces && platform.workbench.native),
      previewLeaseEligible: true,
      resourceIdentity: workbenchResourceKey(current.resource.resource),
      sessionKey: key,
    })
    // A live result still registers its resource while its conversation is
    // hidden, but must not take over another conversation or the new-chat page.
    return workbenchStore.openItem(item, {
      activate: item.scope.type !== 'session' || item.scope.id === workbenchStore.activeSessionId,
    })
  },
  onError: error => {
    const classified = classifyArtifactProductError(error)
    const translated = t(classified.messageKey)
    pushToast(translated === classified.messageKey ? classified.fallbackMessage : translated,
      { tone: 'danger', duration: 9000 })
  },
})

async function openWorkspacePreviewExplicit(...args: Parameters<typeof workspacePreviewOpening.open>) {
  const owner = workbenchOwnerKey.value
  const opened = await workspacePreviewOpening.open(...args)
  if (opened && owner === workbenchOwnerKey.value && owner === workbenchStore.activeSessionId) {
    workbenchStore.requestReveal()
  }
}

function openArtifact(artifact: ArtifactPayload): boolean {
  // All file entry points share ordering, including synchronous legacy/media
  // opens that must retire an older document request still awaiting transport.
  const isCurrent = beginWorkbenchPreviewRequest()
  if (!isCurrent()) return false
  // Persisted artifacts also carry this provenance. Only id-less workspace
  // actions already carry the document/session identity needed by this helper.
  if (artifact.source === 'workspace-preview' && !artifact.id) {
    void openWorkspacePreviewExplicit(
      typeof artifact.documentId === 'string' ? artifact.documentId : '',
      artifact.session_key || '',
      typeof artifact.previewPagePath === 'string' ? artifact.previewPagePath : undefined,
    )
    return true
  }
  // Generated images are also inline media. Route every visual artifact to
  // the authenticated lightbox before the inline-focus fallback so clicking
  // either the thumbnail or its open affordance actually previews it.
  if (artifactCategory(artifact) === 'visual' && sessionKey.value) {
    artifactImageLightbox.open({
      artifact,
      navigationArtifacts: sessionArtifacts.value,
      sessionKey: sessionKey.value,
      ownerSessionKey: workbenchOwnerKey.value,
    })
    return true
  }
  if (
    isInlineMediaArtifact(artifact)
    || (
      artifactWorkbenchPreviewKind(artifact) === 'unsupported'
      && !isOfficeArtifact(artifact)
    )
  ) {
    return focusInlineDeliverable(artifact)
  }
  if (!workbenchEnabled.value || !sessionKey.value) return false
  if (
    attachmentWorkbenchPreviewEnabled.value
    && (
      artifactWorkbenchPreviewKind(artifact) === 'html'
      || isOfficePreviewFormat(artifactWorkbenchPreviewKind(artifact))
    )
    && (
      (typeof artifact.id === 'string' && artifact.id.trim())
      || (typeof artifact.documentId === 'string' && artifact.documentId.trim())
      || (typeof artifact.document_id === 'string' && artifact.document_id.trim())
    )
  ) {
    void openDeliverableWorkbenchResource(artifact)
    return true
  }
  return openLegacyArtifactWorkbench(artifact)
}

function closeDeliverables() {
  deliverablesOpen.value = false
  focusHeaderAction('deliverables')
}

/* ── Fork ──────────────────────────────────────────────────────────── */

function clearForkTransition(generation?: number) {
  if (
    generation !== undefined
    && forkTransition.value?.generation !== generation
  ) return
  const clearedGeneration = generation ?? forkTransition.value?.generation
  forkTransition.value = null
  forkTransitionLifetime.invalidate(clearedGeneration)
}

function isForkTransitionActive(generation: number): boolean {
  return Boolean(
    chatViewActive
    && !chatViewDisposed
    && forkTransitionLifetime.isCurrent(generation)
    && forkTransition.value?.generation === generation
  )
}

function failForkTransition(
  generation: number,
  reason: NonNullable<ForkTransitionState['errorReason']>,
  error: unknown,
) {
  if (!isForkTransitionActive(generation)) return
  const transition = forkTransition.value!
  console.warn('Fork child hand-off failed:', error instanceof Error ? error.message : error)
  const firstFailure = transition.phase !== 'error'
  forkTransition.value = {
    ...transition,
    phase: 'error',
    errorReason: reason,
  }
  if (firstFailure) pushToast(t('chat.toast.forkOpenFailed'), { tone: 'warn' })
}

async function retryForkTransition() {
  const transition = forkTransition.value
  if (
    !transition?.targetKey
    || transition.phase !== 'error'
    || !isForkTransitionActive(transition.generation)
  ) return
  const retryPhase = forkNavigationPhase(transition.targetKey, transition.parentKey)
  forkTransition.value = {
    ...transition,
    phase: retryPhase,
    errorReason: undefined,
  }
  try {
    if (
      sessionKey.value !== transition.targetKey
      || readSessionFromUrl() !== transition.targetKey
    ) {
      const navigationFailure = await router.push({
        path: '/chat',
        query: { session: transition.targetKey },
      })
      if (!isForkTransitionActive(transition.generation)) return
      if (navigationFailure && readSessionFromUrl() !== transition.targetKey) {
        throw navigationFailure
      }
      return
    }
    if (livePhase.value === 'degraded') void retryLive()
    void retryHistory()
  } catch (error) {
    failForkTransition(transition.generation, 'navigation', error)
  }
}

async function returnToForkParent() {
  const transition = forkTransition.value
  if (!transition || !isForkTransitionActive(transition.generation)) return
  if (
    sessionKey.value === transition.parentKey
    && readSessionFromUrl() === transition.parentKey
  ) {
    if (
      transition.targetKey === transition.parentKey
      && historySessionKey.value === transition.parentKey
      && historyState.value.initialLoadStatus !== 'ready'
    ) {
      if (transition.phase === 'error') {
        await retryForkTransition()
        if (!isForkTransitionActive(transition.generation)) return
      }
      return
    }
    clearForkTransition(transition.generation)
    return
  }
  forkTransition.value = {
    ...transition,
    targetKey: transition.parentKey,
    phase: 'returning',
    errorReason: undefined,
  }
  try {
    const navigationFailure = await router.push({
      path: '/chat',
      query: { session: transition.parentKey },
    })
    if (!isForkTransitionActive(transition.generation)) return
    if (navigationFailure && readSessionFromUrl() !== transition.parentKey) {
      throw navigationFailure
    }
  } catch (error) {
    failForkTransition(transition.generation, 'navigation', error)
  }
}

async function forkConversation(throughTurnId?: string) {
  const parentKey = sessionKey.value
  if (!parentKey || forkTransition.value) return
  if (pendingSessionIntent.value === 'new_chat' || isStreaming.value) return
  const normalizedTurnId = throughTurnId?.trim() || undefined
  const generation = forkTransitionLifetime.begin()
  if (!generation) return
  forkTransition.value = {
    generation,
    parentKey,
    childKey: '',
    targetKey: parentKey,
    ...(normalizedTurnId ? { throughTurnId: normalizedTurnId } : {}),
    phase: 'creating',
    previewMessages: snapshotForkPreviewMessages(renderedMessages.value, normalizedTurnId),
  }
  try {
    const res = await sessionLifecycle.fork({
      key: parentKey,
      ...(normalizedTurnId ? { throughTurnId: normalizedTurnId } : {}),
    })
    if (!isForkTransitionActive(generation)) return
    const childKey = res.key
    if (sessionKey.value !== parentKey) {
      clearForkTransition(generation)
      return
    }
    // The fork result carries only the child key; the sidebar row synthesized
    // before the next sessions.list snapshot would otherwise have no project
    // binding and float to the section's top level. Mirror adoptResponseSession:
    // carry the parent's project onto the child until the durable row confirms it.
    const forkWorkspaceId = freshTaskDraft.materializedWorkspaceBySession.value[parentKey]
      || boundWorkspaceId.value
    if (forkWorkspaceId) {
      freshTaskDraft.bindMaterializedProjectTask(childKey, forkWorkspaceId)
    }
    forkTransition.value = {
      ...forkTransition.value,
      childKey,
      targetKey: childKey,
      phase: 'opening',
    }
    const navigationFailure = await router.push({
      path: '/chat',
      query: { session: childKey },
    })
    if (!isForkTransitionActive(generation)) return
    if (navigationFailure && readSessionFromUrl() !== childKey) {
      throw navigationFailure
    }
  } catch (err) {
    if (!isForkTransitionActive(generation)) return
    const childCreated = Boolean(forkTransition.value?.childKey)
    if (childCreated) {
      failForkTransition(generation, 'navigation', err)
    } else if (forkTransition.value?.generation === generation) {
      console.warn('Fork failed:', err)
      clearForkTransition(generation)
      pushToast(t('chat.toast.forkFailed'), { tone: 'danger' })
    }
  }
}

// Owner recovery for a run paused by the sandbox denial ledger (the terminal
// error card exposes a Resume button). Clearing the pause lets the next turn
// proceed; the run itself already ended, so we prompt the user to resend.
const sandboxResumePending = ref(false)
const resumedSandboxTurn = ref<SandboxResumeIdentity | null>(null)
const eligibleSandboxResumeTurnId = computed(() => currentSandboxResumeTurnId(
  renderedMessages.value,
  {
    sessionKey: sessionKey.value,
    taskId: chatTaskId(runStatus.value.task),
    taskStatus: runStatus.value.status,
    connectionAvailable: gatewayAccess.isAvailable && gatewayAccess.isAuthenticated
      && livePhase.value === 'ready',
    busy: sessionHasActiveWork.value || chatSend.sendPending.value || isStopPending.value,
    shareMode: shareMode.value,
    forkPreview: Boolean(forkTransition.value),
  },
))

function sandboxResumeIdentity(): SandboxResumeIdentity {
  return {
    sessionKey: sessionKey.value,
    turnId: eligibleSandboxResumeTurnId.value,
    epoch: currentEpoch.value,
    viewEpoch: scrollEpoch.value,
  }
}

const sandboxResumeTurnId = computed(() => {
  if (sandboxResumePending.value) return ''
  if (resumedSandboxTurn.value && isCurrentSandboxResume(resumedSandboxTurn.value, sandboxResumeIdentity())) return ''
  return eligibleSandboxResumeTurnId.value
})

async function resumeSandbox(message: ChatRenderedMessage, sourceSessionKey: string) {
  const captured = sandboxResumeIdentity()
  if (chatViewDisposed || !sandboxResumeTurnId.value
    || sourceSessionKey !== captured.sessionKey
    || sandboxResumeMessageTurnId(message) !== captured.turnId) return
  sandboxResumePending.value = true
  const isCurrent = () => !chatViewDisposed && isCurrentSandboxResume(captured, sandboxResumeIdentity())
  try {
    const result = await sandboxRuntime.resumeSession(captured.sessionKey)
    if (!isCurrent()) return
    if (result.sessionKey !== captured.sessionKey || result.autonomousPaused) {
      pushToast(localizedChatErrorMessage(undefined, ''), { tone: 'danger' })
      return
    }
    resumedSandboxTurn.value = captured
    messages.value.push({
      role: 'system',
      text: t('chat.sandboxResumed'),
      ts: new Date().toISOString(),
    })
  } catch (err) {
    console.warn('Sandbox resume failed:', err)
    if (isCurrent()) pushToast(localizedChatErrorMessage(undefined, ''), { tone: 'danger' })
  } finally {
    sandboxResumePending.value = false
  }
}

const {
  copyState: sessionCopyState,
  copyIconName: sessionCopyIcon,
  copyLiveText: sessionCopyLiveText,
  onCopyClick: copySessionLink,
  resetCopyFeedback: resetSessionCopyFeedback,
} = useCopyFeedback(async () => {
  const key = sessionKey.value
  const epoch = gatewayAccess.subscriptionEpoch
  const isCurrent = () => !chatViewDisposed
    && sessionKey.value === key
    && gatewayAccess.subscriptionEpoch === epoch
  if (!key || !isCurrent()) return false
  try {
    const link = await currentSessionLink(key, platform)
    if (!isCurrent()) return false
    await copyTextWithFallback(link)
    return isCurrent()
  } catch {
    if (isCurrent()) pushToast(t('chat.toast.copyFailed'), { tone: 'danger' })
    return false
  }
})
watch([sessionKey, () => gatewayAccess.subscriptionEpoch], resetSessionCopyFeedback, { flush: 'sync' })

// App owns the header component. This view registers one stable set of refs and
// commands; draft materialization only changes those refs and never rebuilds
// the header subtree. The owner token makes delayed teardown harmless.
const workbenchSessionPreparation = useWorkbenchSessionPreparation({
  lifecycle: sessionLifecycle,
  state: () => {
    const model = newTaskModelSelection.value
    const workspaceId = pendingWorkspaceId.value
    return {
      key: sessionKey.value,
      durable: !isDraftSurface(),
      canCreate: !chatViewDisposed && gatewayAccess.isAvailable && gatewayAccess.isAuthenticated
        && gatewayAccess.isLocalOwner && pendingSessionIntent.value === 'new_chat'
        && !sessionHasActiveWork.value && !acceptanceStopAvailable.value
        && !acceptanceRecoveryPending.value && !acceptanceStopPending.value
        && !projectBindingBusy.value && !goalBusy.value && !planModeBusy.value
        && !modelRoutingMutationBusy.value && !newTaskModelsLoading.value && pendingQueue.value.length === 0
        && ['none', 'ready'].includes(activeWorkspaceStatus.value),
      scope: JSON.stringify([
        sessionKey.value, pendingSessionIntent.value, route.fullPath, workbenchPreparationNavigationEpoch,
        gatewayAccess.subscriptionEpoch, deliveryIdentity.value, workspaceId, boundWorkspaceId.value,
        model?.model, model?.provider, initialRoutingMode.value, initialCollaborationMode.value,
      ]),
      request: {
        agentId: agentIdFromSessionKey(sessionKey.value), kind: 'webchat',
        ...(workspaceId ? { workspaceId } : {}),
        ...(model ? { model: model.model, provider: model.provider } : {}),
      },
    }
  },
  configure: async (state, isCurrent) => {
    const mode = initialRoutingMode.value ?? (state.request.model ? 'direct' : null)
    // A failed earlier attempt may have created this same key with another
    // model. Reconcile the current draft pin (including clearing one) under CAS.
    await configureWorkbenchSessionRouting(sessionRouting, state.key, mode,
      state.request.model && state.request.provider
        ? { model: state.request.model, provider: state.request.provider } : null,
      isCurrent)
    if (!isCurrent()) return
    if (planCenter.available('mode')) {
      await configureWorkbenchSessionCollaboration(planCenter, state.key,
        initialCollaborationMode.value, collaboration.value.revision, isCurrent)
    }
  },
  commit: async key => {
    const connectionEpoch = gatewayAccess.subscriptionEpoch
    const workspaceId = pendingWorkspaceId.value
    if (workspaceId) freshTaskDraft.bindMaterializedProjectTask(key, workspaceId)
    // Persist the existing key: changing keys here would retire attachment and
    // annotation ownership and restore a different composer's stored draft.
    persistSession(key, { updateRoute: false, source: 'chatView.workbenchMaterialized' })
    pendingSessionIntent.value = null
    activeProjectWorkspace.acceptPendingBinding(workspaceId)
    workbenchMaterializedSessionKey = key
    await router.replace({ path: '/chat', query: { session: key } })
    if (chatViewDisposed || sessionKey.value !== key || isDraftSurface()
      || gatewayAccess.subscriptionEpoch !== connectionEpoch) return false
    // Let the route's draft-to-durable watchers retire their provisional
    // metadata before starting the replacement authoritative subscription.
    startSessionBootstrap({ includeHistory: false, force: true })
    return true
  },
})
watch(workbenchSessionPreparation.busy, value => {
  workbenchSessionPreparing.value = value
}, { flush: 'sync' })

const chatRouteHeader = useChatRouteHeaderBridge()
const chatRouteHeaderRegistration = props.embedded
  ? { focusAction: (_action: ChatRouteHeaderAction) => false, release: () => false }
  : chatRouteHeader.register({
  sessionKey,
  sessionDurable: computed(() => !isDraftSurface()),
  // Bootstrap owns whether a history read is needed (materialized drafts skip
  // it). A failed workspace lookup is settled, not an endless loading state.
  sessionLoading: computed(() => !activeProjectWorkspace.refreshing.value
    && (activeWorkspaceStatus.value === 'resolving'
      || !isDraftSurface() && ['idle', 'loading'].includes(chatSessionBootstrap.historyPhase.value))),
  sessionRefreshing: activeProjectWorkspace.refreshing,
  sessionContext: computed(() => JSON.stringify([
    sessionKey.value, gatewayAccess.deliveryIdentity, gatewayAccess.subscriptionEpoch, currentEpoch.value,
  ])),
  sessionPreparable: workbenchSessionPreparation.canPrepare,
  workspaceId: boundWorkspaceId,
  workspaceReady: computed(() => activeWorkspaceStatus.value === 'ready'),
  workspaceResolved: computed(() => ['none', 'ready', 'unavailable', 'removed'].includes(activeWorkspaceStatus.value)),
  visible: computed(() => !isNewChatLanding.value),
  title: currentChatTitle,
  optimisticTitle: computed(() => (
    optimisticSessionTitle.value?.key === sessionKey.value
      ? optimisticSessionTitle.value.title
      : ''
  )),
  copyState: sessionCopyState,
  copyIcon: sessionCopyIcon,
  copyLiveText: sessionCopyLiveText,
  deliverableCount: headerDeliverableCount,
  hasNewDeliverable,
  shareMode,
  shareableMessageCount,
  findState: chatFind.state,
}, {
  prepareWorkbenchSession: workbenchSessionPreparation.prepare,
  openDeliverables,
  startShare: startShareMode,
  copySessionLink,
  restoreComposerFocus: () => composerRef.value?.focusTextarea(),
  openFind: openChatFind,
  updateFindQuery: chatFind.updateQuery,
  searchFind: query => { void chatFind.search(query) },
  navigateFind: chatFind.navigate,
  closeFind: () => chatFind.close(),
})

/* ── Share export ──────────────────────────────────────────────────── */

function startShareMode() {
  if (shareableMessageCount.value === 0) return
  if (chatFind.open.value) chatFind.close()
  shareMode.value = true
  selectedShareMessageIds.value = new Set()
  nextTick(() => shareBannerRef.value?.focus())
}

function endShareMode() {
  // Exiting tears down the banner and the bubble pickers; if focus was inside
  // ANY of that mode UI it would drop to <body>, so return it to the entry
  // button in every case.
  const active = document.activeElement
  const modeUiHadFocus = !!shareBannerRef.value?.contains(active)
    || !!(active instanceof HTMLElement
      && active.closest('[data-share-control], .msg-user--share-mode, .msg-ai--share-mode'))
  shareMode.value = false
  selectedShareMessageIds.value = new Set()
  // Leaving share mode invalidates any open preview (the selection it rendered
  // is gone), so drop the modal and its object URL alongside the mode.
  if (sharePreview.value) {
    URL.revokeObjectURL(sharePreview.value.url)
    sharePreview.value = null
  }
  if (modeUiHadFocus) focusHeaderAction('share')
}

function toggleShareMessage(messageId: string) {
  const next = new Set(selectedShareMessageIds.value)
  if (next.has(messageId)) next.delete(messageId)
  else next.add(messageId)
  selectedShareMessageIds.value = next
}

// Save renders the selected bubbles to a PNG blob and opens the preview modal;
// it no longer downloads directly. Share mode stays active while previewing so
// the user can still adjust the selection after closing the modal — it only
// ends once they commit with Download.
async function saveShareImage() {
  if (selectedShareMessageIds.value.size === 0 || shareSaving.value) return
  shareSaving.value = true
  try {
    await nextTick()
    const result = await chatShareExport.buildShareImage(selectedShareMessageIds.value, {
      theme: shareTheme.value,
    })
    if (!result) {
      pushToast(t('chat.toast.shareSaveFailed'), { tone: 'danger' })
      return
    }
    const url = URL.createObjectURL(result.blob)
    sharePreview.value = { url, blob: result.blob, filename: result.filename }
  } catch (err) {
    console.warn('Share image export failed:', err)
    pushToast(t('chat.toast.shareSaveFailed'), { tone: 'danger' })
  } finally {
    shareSaving.value = false
  }
}

function onShareDownload() {
  const preview = sharePreview.value
  if (!preview) return
  downloadBlob(preview.blob, preview.filename)
  pushToast(t('chat.toast.saved', { filename: preview.filename }), { duration: 4000 })
  // endShareMode revokes the preview URL and drops the modal. The modal's
  // Download button held focus outside the banner, so restore the best visible
  // Share entry (or the stable session-actions trigger) explicitly.
  endShareMode()
  focusHeaderAction('share')
}

async function onShareCopy() {
  const preview = sharePreview.value
  if (!preview) return
  const ok = await copyImageToClipboard(preview.blob)
  // Approved decision: the modal stays open after a copy so the user can copy
  // again or then download; only Download / Cancel / Escape closes it.
  if (!ok) pushToast(t('chat.toast.copyNotSupported'), { tone: 'danger' })
}

// Re-render the image in the chosen theme, swapping the object URL in place so
// the modal stays open and shows a busy state during the rebuild.
async function onShareSetTheme(next: ShareExportTheme) {
  if (next === shareTheme.value && sharePreview.value) return
  shareTheme.value = next
  if (!sharePreview.value || shareSaving.value) return
  shareSaving.value = true
  try {
    const result = await chatShareExport.buildShareImage(selectedShareMessageIds.value, { theme: next })
    if (!result) {
      pushToast(t('chat.toast.sharePreviewUpdateFailed'), { tone: 'danger' })
      return
    }
    const previous = sharePreview.value
    sharePreview.value = {
      url: URL.createObjectURL(result.blob),
      blob: result.blob,
      filename: result.filename,
    }
    if (previous) URL.revokeObjectURL(previous.url)
  } catch (err) {
    console.warn('Share image re-render failed:', err)
    // Not shareSaveFailed: nothing was being saved here — the theme switch
    // only re-renders the preview, so the copy must name that action.
    pushToast(t('chat.toast.sharePreviewUpdateFailed'), { tone: 'danger' })
  } finally {
    shareSaving.value = false
  }
}

// Close the preview without leaving share mode: revoke the URL and restore
// focus. While share mode is still active the header Share button is unmounted
// (v-if="!shareMode"), so focus returns to the share banner — the mode's anchor
// and where startShareMode put it; only once the mode has ended does the entry
// button exist to receive focus.
function closeSharePreview() {
  const preview = sharePreview.value
  if (preview) URL.revokeObjectURL(preview.url)
  sharePreview.value = null
  nextTick(() => {
    if (shareMode.value) shareBannerRef.value?.focus()
    else chatRouteHeaderRegistration.focusAction('share')
  })
}

// The export composable owns all filename composition and slugging (it is
// CJK-aware). Hand it the raw human title and nothing else — pre-mangling here
// (e.g. stripping non-ASCII) would erase Chinese titles before the slugger sees
// them, and pre-composing a filename only forced the composable to take it back
// apart.
function shareTitle(): string {
  return currentChatTitle.value
}

/* ── Streaming ─────────────────────────────────────────────────────── */

function scrollToBottom() {
  if (!surfaceVisible.value) return
  const epoch = scrollEpoch.value
  const key = sessionKey.value
  nextTick(() => {
    // A stream/event may request a follow while the reader is at the live edge,
    // then the reader can scroll up before Vue applies this next-tick callback.
    // Re-check here so that queued automatic scrolls never override that choice.
    if (
      epoch !== scrollEpoch.value
      || !surfaceVisible.value
      || key !== sessionKey.value
      || !threadRef.value
      || !bottomSentinelRef.value
      || !autoScroll.value
      || findOwnsViewport.value
    ) return
    messageListRef.value?.scrollToEnd({ behavior: 'auto' })
  })
}

function onThreadScroll() {
  const el = threadRef.value
  if (!el) return
  const observedBefore = lastObservedThreadScrollTop
  const currentScrollTop = el.scrollTop
  const scrollMutation = consumeProgrammaticScroll(el)
  if (sessionScrollSwitching) {
    const baseline = sessionScrollBaseline
    const metrics = {
      top: currentScrollTop,
      height: el.scrollHeight,
      clientHeight: el.clientHeight,
    }
    lastObservedThreadScrollTop = currentScrollTop
    // A native scrollbar drag/middle-button auto-scroll has no reliable input
    // event on the thread. Treat it as user input only when the scroll range is
    // otherwise unchanged; layout/hydration changes normally alter height and
    // therefore remain eligible for the one initial live-edge pin.
    if (
      !scrollMutation?.matched
      && baseline
      && baseline.height === metrics.height
      && baseline.clientHeight === metrics.clientHeight
      && Math.abs(metrics.top - baseline.top) > SCROLL_DIRECTION_EPSILON_PX
    ) {
      noteSessionScrollInput()
      const gap = threadDistanceFromEnd(el)
      if (gap > LIVE_EDGE_EPSILON_PX) {
        // A native scrollbar drag or middle-button auto-scroll has no input
        // event of its own. Once it moves the switched-in session away from
        // the live edge, keep following paused just like a wheel/touch gesture.
        readerMovingAway = true
        autoScroll.value = false
      } else {
        readerMovingAway = false
        autoScroll.value = true
      }
    }
    sessionScrollBaseline = metrics
    // Landing samples still establish the floating composer's position. The
    // first reader gesture may arrive before another programmatic event.
    composerRetraction.syncBaseline(currentScrollTop)
    recordChatScrollDiagnostic(
      scrollMutation?.matched ? 'programmatic' : 'session-switch',
      scrollMutation?.matched ? 'applyProgrammaticScroll' : 'browser-or-user',
      el,
      observedBefore,
    )
    return
  }
  const previousScrollTop = scrollMutation?.expectedScrollTop
    ?? lastObservedThreadScrollTop
  // Chromium may coalesce the application's pin and the first reader scroll.
  // Use the recorded application position before measuring that gesture.
  if (scrollMutation) composerRetraction.syncBaseline(scrollMutation.expectedScrollTop)
  lastObservedThreadScrollTop = currentScrollTop
  const gap = threadDistanceFromEnd(el)
  // Native scrollbar drags and middle-button auto-scroll can produce only a
  // scroll event. Application-owned anchor corrections are marked at their
  // write sites, so every other position change belongs to the reader.
  const programmatic = scrollMutation?.matched ?? false
  const intent = programmatic ? null : currentThreadScrollIntent()
  const resizingLiveEdge = autoScroll.value && intent === null
    && sourceLessScrollPointerId === null && messageListRef.value?.hasPendingLayout()
  if (!programmatic && historyNavigationScrollLock.locked) {
    const moved = previousScrollTop !== null
      && Math.abs(currentScrollTop - previousScrollTop) > SCROLL_DIRECTION_EPSILON_PX
    if (intent !== null || (sourceLessScrollPointerId !== null && moved)) {
      interruptHistoryNavigationForReader()
    }
  } else if (!programmatic && !resizingLiveEdge && !historyNavigationScrollLock.locked) {
    const movedUp = previousScrollTop !== null
      && currentScrollTop < previousScrollTop - SCROLL_DIRECTION_EPSILON_PX
    const movedDown = previousScrollTop !== null
      && currentScrollTop > previousScrollTop + SCROLL_DIRECTION_EPSILON_PX
    const leavingLiveEdge = intent === 'up'
      || (gap > LIVE_EDGE_EPSILON_PX && movedUp)
      || (
        previousScrollTop === null
        && autoScroll.value
        && gap > LIVE_EDGE_EPSILON_PX
      )

    if (leavingLiveEdge) {
      readerMovingAway = true
      autoScroll.value = false
    } else if (gap <= LIVE_EDGE_EPSILON_PX) {
      readerMovingAway = false
      historyNavigationScrollLock.updateFromScroll(gap)
    } else if (readerMovingAway) {
      // Browser scroll anchoring can adjust scrollTop without an input event.
      // While the reader is paused, only a definite downward gesture may use
      // the forgiving 60px return threshold; source-less movement must reach
      // the real live edge before following resumes.
      if (intent === 'down' && movedDown) {
        historyNavigationScrollLock.updateFromScroll(gap)
      }
    } else if (movedDown) {
      historyNavigationScrollLock.updateFromScroll(gap)
    } else {
      historyNavigationScrollLock.updateFromScroll(gap)
    }
  }
  if (isNewChatLanding.value || !composerFxEnabled.value) {
    recordChatScrollDiagnostic(
      programmatic ? 'programmatic' : intent ? `user-${intent}` : 'browser-or-user',
      programmatic ? 'applyProgrammaticScroll' : 'onThreadScroll',
      el,
      observedBefore,
    )
    resetComposerRetraction()
    return
  }
  const wasCollapsed = composerCollapsed.value
  composerCollapsed.value = composerRetraction.observe({
    scrollTop: el.scrollTop,
    bottomGap: gap,
    intent,
    canCollapse: !slashOpen.value && (composerRef.value?.canCollapse() ?? true),
    navigationLocked: historyNavigationScrollLock.locked,
  })
  if (composerCollapsed.value !== wasCollapsed) clearPendingComposerScrollIntent()
  recordChatScrollDiagnostic(
    programmatic ? 'programmatic' : intent ? `user-${intent}` : 'browser-or-user',
    programmatic ? 'applyProgrammaticScroll' : 'onThreadScroll',
    el,
    observedBefore,
  )
}

function onThreadWheel(event: WheelEvent) {
  const el = threadRef.value
  if (!el) return
  // A nested scroller may already have called preventDefault(). It still is a
  // real reader gesture and must interrupt an in-flight minimap navigation;
  // ownership below continues to respect the consumed event.
  const direction = getChatWheelDirection(
    {
      deltaX: event.deltaX,
      deltaY: event.deltaY,
      deltaMode: event.deltaMode,
      ctrlKey: event.ctrlKey,
      metaKey: event.metaKey,
      shiftKey: event.shiftKey,
      target: event.target,
      composedPath: () => event.composedPath(),
      defaultPrevented: false,
    },
    el.clientHeight,
  )
  if (!direction) return
  cancelVirtualScroll()
  noteSessionScrollInput()
  // Any wheel gesture inside the transcript takes ownership away from an
  // in-flight minimap animation, including gestures consumed by a nested
  // reasoning/tool scroller. Outside navigation, only a wheel that reaches the
  // thread itself may pause live-edge following.
  if (historyNavigationScrollLock.locked) {
    interruptHistoryNavigationForReader()
  }
  if (!threadConsumesWheel(event, el)) return
  markThreadScrollIntent(direction)
  if (direction === 'up') pauseFollowingForUpwardIntent()
}

function threadConsumesWheel(event: WheelEvent, thread: HTMLElement): boolean {
  const ownership = resolveChatWheelOwnership(event, thread, {
    pageHeight: thread.clientHeight,
    epsilonPx: SCROLL_DIRECTION_EPSILON_PX,
  })
  return ownership?.owner === thread && ownership.canScroll
}

function noteSessionScrollInput() {
  if (sessionScrollSwitching) {
    sessionScrollInputEpoch = scrollEpoch.value
    cancelInitialSessionPin()
    sessionScrollSwitching = false
  }
}

function onThreadTouchStart(event: TouchEvent) {
  if (event.touches.length !== 1) {
    activeTouchIdentifier = null
    return
  }
  const touch = event.touches[0]
  if (!touch) return
  activeTouchIdentifier = touch.identifier
  touchStartX = touch.clientX
  touchStartY = touch.clientY
}

function onThreadTouchMove(event: TouchEvent) {
  const thread = threadRef.value
  if (!thread || activeTouchIdentifier === null || event.touches.length !== 1) return
  const touch = Array.from(event.touches).find(item => item.identifier === activeTouchIdentifier)
  if (!touch) return
  const deltaX = touch.clientX - touchStartX
  const deltaY = touchStartY - touch.clientY
  if (Math.abs(deltaY) <= 2 || Math.abs(deltaX) >= Math.abs(deltaY)) return
  const direction = deltaY > 0 ? 'up' : 'down'
  // A single-finger vertical gesture is user input even when a nested
  // scroller owns the movement. Cancel pending navigation/initial pin first;
  // only the ownership result below is allowed to pause the outer follow.
  cancelVirtualScroll()
  noteSessionScrollInput()
  interruptHistoryNavigationForReader()
  const ownership = resolveChatWheelOwnership({
    deltaX: 0,
    deltaY: direction === 'up' ? -1 : 1,
    defaultPrevented: event.defaultPrevented,
    target: event.target,
    composedPath: () => event.composedPath(),
  }, thread, { epsilonPx: SCROLL_DIRECTION_EPSILON_PX })
  if (ownership?.owner !== thread || !ownership.canScroll) return
  markThreadScrollIntent(direction)
  if (direction === 'up') pauseFollowingForUpwardIntent()
}

function onThreadTouchEnd() {
  activeTouchIdentifier = null
}

function onThreadPointerDown(event: PointerEvent) {
  if (event.pointerType === 'touch' || event.isPrimary === false) return
  if (
    event.button === 1
    || (event.button === 0 && event.target === event.currentTarget)
  ) {
    sourceLessScrollPointerId = event.pointerId
  }
  if (event.button !== 0) return
  activePointerId = event.pointerId
  pointerStartX = event.clientX
  pointerStartY = event.clientY
}

function onThreadPointerMove(event: PointerEvent) {
  if (
    activePointerId === null
    || event.pointerId !== activePointerId
    || event.buttons === 0
    || event.isPrimary === false
  ) return
  const deltaX = event.clientX - pointerStartX
  const deltaY = pointerStartY - event.clientY
  if (Math.abs(deltaY) <= 3 || Math.abs(deltaX) >= Math.abs(deltaY)) return
  cancelVirtualScroll()
  noteSessionScrollInput()
  const direction = deltaY > 0 ? 'up' : 'down'
  interruptHistoryNavigationForReader()
  const thread = threadRef.value
  if (!thread) return
  const ownership = resolveChatWheelOwnership({
    deltaX: 0,
    deltaY: direction === 'up' ? -1 : 1,
    defaultPrevented: event.defaultPrevented,
    target: event.target,
    composedPath: () => event.composedPath(),
  }, thread, { epsilonPx: SCROLL_DIRECTION_EPSILON_PX })
  if (ownership?.owner !== thread || !ownership.canScroll) return
  markThreadScrollIntent(direction)
  if (direction === 'up') pauseFollowingForUpwardIntent()
}

function onThreadPointerEnd(event: PointerEvent) {
  if (activePointerId === event.pointerId) activePointerId = null
  if (sourceLessScrollPointerId === event.pointerId) sourceLessScrollPointerId = null
}

function onThreadScrollKeydown(event: KeyboardEvent) {
  // Leave browser/assistive-technology shortcuts and IME composition alone;
  // only an unmodified navigation key should affect chat follow state.
  if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return
  const up = event.key === 'ArrowUp'
    || event.key === 'PageUp'
    || event.key === 'Home'
    || (event.key === ' ' && event.shiftKey)
  const down = event.key === 'ArrowDown'
    || event.key === 'PageDown'
    || event.key === 'End'
    || (event.key === ' ' && !event.shiftKey)
  if (event.target !== event.currentTarget) {
    // Independent reasoning/tool/questionnaire regions own their keyboard
    // scroll. They still cancel a pending navigation or session pin, but must
    // not pause the outer transcript when their own range can move.
    const target = event.target instanceof HTMLElement ? event.target : null
    const region = target?.closest('[role="region"][tabindex="0"]')
    if (
      !target
      || region !== target
      || (!up && !down)
    ) return
    cancelVirtualScroll()
    noteSessionScrollInput()
    if (historyNavigationScrollLock.locked) interruptHistoryNavigationForReader()
    return
  }
  if (up || down) {
    cancelVirtualScroll()
    noteSessionScrollInput()
    if (historyNavigationScrollLock.locked) interruptHistoryNavigationForReader()
    markThreadScrollIntent(up ? 'up' : 'down')
  }
  if (up) pauseFollowingForUpwardIntent()
}

function pauseFollowingForUpwardIntent() {
  const el = threadRef.value
  if (!el || el.scrollTop <= SCROLL_DIRECTION_EPSILON_PX) return
  lastObservedThreadScrollTop = el.scrollTop
  readerMovingAway = true
  autoScroll.value = false
}

/**
 * Mark a deliberate in-thread destination jump as application-owned. The
 * lock prevents intermediate smooth-scroll frames from looking like reader
 * input; wheel/touch/keyboard handlers can cancel it through the returned
 * callback, and the session epoch makes a late `scrollend` harmless.
 */
function beginActiveThreadNavigation(smooth: boolean): () => void {
  const thread = threadRef.value
  const epoch = scrollEpoch.value
  const key = sessionKey.value
  if (activeHistoryNavigationEpoch !== null) {
    conversationMinimapRef.value?.cancelNavigation()
  }
  cancelActiveThreadNavigation()
  if (!thread) return () => {}

  historyNavigationScrollLock.start()
  let finished = false
  const finish = () => {
    if (finished) return
    finished = true
    thread.removeEventListener('scrollend', finish)
    if (activeThreadNavigationTimer !== null) {
      window.clearTimeout(activeThreadNavigationTimer)
      activeThreadNavigationTimer = null
    }
    if (activeThreadNavigationCancel === finish) activeThreadNavigationCancel = null
    if (epoch !== scrollEpoch.value || key !== sessionKey.value) return
    historyNavigationScrollLock.finish()
    syncComposerRetractionFromThread(false)
  }
  activeThreadNavigationCancel = finish
  thread.addEventListener('scrollend', finish, { once: true })
  activeThreadNavigationTimer = window.setTimeout(finish, smooth ? 1800 : 180)
  return finish
}

function cancelActiveThreadNavigation() {
  const thread = threadRef.value
  if (thread && activeThreadNavigationCancel) {
    try {
      // Abort a native smooth scroll before releasing the lock; otherwise its
      // late frames can continue into the next destination/session.
      thread.scrollTo({ top: thread.scrollTop, behavior: 'auto' })
    } catch {
      // Older WebViews may not implement ScrollToOptions.
    }
  }
  activeThreadNavigationCancel?.()
  activeThreadNavigationCancel = null
  if (activeThreadNavigationTimer !== null) {
    window.clearTimeout(activeThreadNavigationTimer)
    activeThreadNavigationTimer = null
  }
}

function interruptHistoryNavigationForReader() {
  if (!historyNavigationScrollLock.locked) return
  const firstInterruption = historyNavigationScrollLock.interrupt()
  readerMovingAway = true
  autoScroll.value = false
  if (firstInterruption) conversationMinimapRef.value?.cancelNavigation()
  if (firstInterruption) cancelActiveThreadNavigation()
}

function syncComposerRetractionFromThread(updateFollow = true) {
  const el = threadRef.value
  if (!el) return
  clearPendingComposerScrollIntent()
  const gap = threadDistanceFromEnd(el)
  if (updateFollow) historyNavigationScrollLock.updateFromScroll(gap)
  composerCollapsed.value = composerRetraction.observe({
    scrollTop: el.scrollTop,
    bottomGap: gap,
    intent: null,
    canCollapse: !slashOpen.value && (composerRef.value?.canCollapse() ?? true),
    navigationLocked: false,
  })
}

function onHistoryNavigate() {
  activeHistoryNavigationEpoch = scrollEpoch.value
  activeHistoryNavigationSessionKey = sessionKey.value
  syncComposerRetractionFromThread()
  historyNavigationScrollLock.start()
}

function onHistoryNavigateEnd() {
  const navigationEpoch = activeHistoryNavigationEpoch
  const navigationSessionKey = activeHistoryNavigationSessionKey
  activeHistoryNavigationEpoch = null
  activeHistoryNavigationSessionKey = ''
  if (
    navigationEpoch !== scrollEpoch.value
    || navigationSessionKey !== sessionKey.value
  ) return
  const navigationInterrupted = historyNavigationScrollLock.finish()
  // Smooth-scroll frames and the final arrival are navigation, not transcript
  // browsing gestures. If the reader interrupted the motion, establish only a
  // composer baseline and preserve their pause unless they reached true bottom.
  syncComposerRetractionFromThread(!navigationInterrupted)
  if (navigationInterrupted) {
    const el = threadRef.value
    const gap = threadDistanceFromEnd(el)
    if (gap <= LIVE_EDGE_EPSILON_PX) {
      readerMovingAway = false
      historyNavigationScrollLock.updateFromScroll(gap)
    }
  }
  if (autoScroll.value) expandComposer()
}

// Show the jump-to-latest affordance whenever the reader has scrolled up off the
// live edge. Upward reader movement releases the follow immediately; scrolling
// back within 60px of the bottom resumes it.
const showJumpToLatest = computed(() => !autoScroll.value && messages.value.length > 0)
watch(showJumpToLatest, showing => {
  if (showing || document.activeElement !== jumpToLatestButtonRef.value) return
  threadRef.value?.focus({ preventScroll: true })
}, { flush: 'sync' })

function jumpToLatest() {
  if (chatFind.open.value) chatFind.close(false)
  conversationMinimapRef.value?.cancelNavigation()
  cancelActiveThreadNavigation()
  historyNavigationScrollLock.finish()
  expandComposer()
  autoScroll.value = true
  scrollToBottom()
}

/* ── Tool calls ────────────────────────────────────────────────────── */

function showToolResultModal(content: string, title = t('chat.toolResult'), context?: ToolResultContext) {
  toolResultModal.value = { open: true, title, content, context }
}

/* ── Attachments ───────────────────────────────────────────────────── */

function dragEventHasFiles(e: DragEvent): boolean {
  const types = Array.from(e.dataTransfer?.types || [])
  return types.includes('Files')
}

function onChatDragEnter(e: DragEvent) {
  if (!dragEventHasFiles(e)) return
  e.preventDefault()
  if (replanActive.value) return
  threadDragDepth.value += 1
  threadDragOver.value = true
}

function onChatDragOver(e: DragEvent) {
  if (!dragEventHasFiles(e)) return
  e.preventDefault()
  if (replanActive.value) {
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'none'
    return
  }
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
  threadDragOver.value = true
}

function onChatDragLeave(e: DragEvent) {
  if (!dragEventHasFiles(e)) return
  threadDragDepth.value = Math.max(0, threadDragDepth.value - 1)
  if (threadDragDepth.value === 0) {
    threadDragOver.value = false
  }
}

function isImageDropFile(file: File): boolean {
  const mime = typeof file.type === 'string' ? file.type.toLowerCase() : ''
  return mime.startsWith('image/') || /\.(?:png|jpe?g|gif|webp)$/i.test(file.name || '')
}

async function onChatDrop(e: DragEvent) {
  e.preventDefault()
  threadDragDepth.value = 0
  threadDragOver.value = false
  if (!dragEventHasFiles(e)) return
  if (replanActive.value) {
    pushToast(t('chat.plan.attachmentsUnavailable'), { tone: 'warn' })
    return
  }
  const files = Array.from(e.dataTransfer?.files || [])
  if (files.length === 0) return
  const fallbackFiles = await localPathPicker.appendNativeDrop(files, isImageDropFile)
  if (fallbackFiles === null) return
  if (fallbackFiles.length > 0) await addAttachments(fallbackFiles)
  composerRef.value?.focusTextarea()
}

/**
 * Some browser hosts expose a paste as the post-insertion input event but do
 * not provide a usable ClipboardEvent for the document-level listener.
 */
function handleLongPastedInput(text: string, event?: InputEvent): boolean {
  if (!composerRef.value?.isTextareaFocused()) return false
  if (replanActive.value) return false

  // The input event fires after the browser has inserted the paste. Prefer its
  // data payload so a paste appended to an existing instruction becomes an
  // attachment while the instruction remains in the composer. Hosts that do
  // not expose `data` fall back to the full field value, which preserves the
  // previous behavior for a paste-only composer.
  const pastedText = typeof event?.data === 'string' && event.data.length > 0
    ? event.data
    : text
  if (!isLongPlainTextPaste(pastedText)) return false

  if (typeof event?.data === 'string'
    && event.data.length > 0) {
    const caret = event.target instanceof HTMLTextAreaElement
      ? event.target.selectionStart : composerRef.value?.getSelection().start ?? text.length
    const start = Math.max(0, caret - event.data.length)
    composerText.value = `${text.slice(0, start)}${text.slice(caret)}`
  } else {
    composerText.value = ''
  }
  autoResizeTextarea()
  const file = new File([pastedText], pastedTextAttachmentName(pastedText), { type: 'text/plain' })
  void addAttachments([file], { origin: 'paste' })
  return true
}

/* ── Textarea ──────────────────────────────────────────────────────── */

function autoResizeTextarea() {
  composerRef.value?.resizeTextarea()
}

/* ── Clipboard paste ───────────────────────────────────────────────── */

function ownsConversationInput(target: EventTarget | null): boolean {
  const element = target instanceof Element ? target : document.activeElement
  const surface = element?.closest('.chat')
  if (surface) return surface === chatRootRef.value
  // Workbench editors and previews own their keyboard/clipboard input. The
  // route surface is the default only when no other interactive surface owns it.
  if (element?.closest('#workbench-panel,[data-workbench-surface]')) return false
  return !props.embedded
}

function onDocumentPaste(e: ClipboardEvent) {
  if (!ownsConversationInput(e.target)) return
  // Pastes aimed at another editable surface (clarify/approval inputs, the
  // command palette) or at an open dialog keep their default behavior — only
  // composer-bound pastes claim clipboard files, mirroring onDocumentKeydown.
  if (!shouldCaptureFilePaste(e.target, {
    composerTextareaFocused: composerRef.value?.isTextareaFocused() ?? false,
    composerEditor: composerRef.value?.editorElement(),
    dialogLayerOpen: hasOpenDialogLayer(),
  })) return
  const files = collectClipboardFiles(e.clipboardData)
  if (files.length === 0) {
    if (!composerRef.value?.isTextareaFocused()) return
    const text = collectClipboardText(e.clipboardData)
    if (!isLongPlainTextPaste(text)) return
    if (replanActive.value) {
      e.preventDefault()
      pushToast(t('chat.plan.attachmentsUnavailable'), { tone: 'warn' })
      return
    }
    e.preventDefault()
    const file = new File([text], pastedTextAttachmentName(text), { type: 'text/plain' })
    void addAttachments([file], { origin: 'paste' })
    return
  }
  if (replanActive.value) {
    e.preventDefault()
    pushToast(t('chat.plan.attachmentsUnavailable'), { tone: 'warn' })
    return
  }
  void addAttachments(files)
  // File managers and screenshot tools put both the file and its name/path as
  // text on the clipboard; once we have attached the files, suppress the
  // default paste so that text is not also dumped into the composer (and then
  // sent to the agent). Plain-text pastes with no file fall through unchanged.
  e.preventDefault()
}

/* ── Document keydown (ESC) ────────────────────────────────────────── */

function onDocumentKeydown(e: KeyboardEvent) {
  if (!ownsConversationInput(e.target)) return
  if (e.defaultPrevented) return
  if (e.isComposing || e.keyCode === 229) return
  if (hasOpenDialogLayer()) return
  if (isChatFindShortcut(e)) {
    const target = e.target instanceof Element ? e.target : null
    // Editors and artifact/embedded document surfaces retain their own find.
    if (isNewChatLanding.value || forkTransition.value || shareMode.value
      || target?.closest('.monaco-editor,.cm-editor,iframe')) return
    e.preventDefault()
    if (!e.repeat) openChatFind()
    return
  }
  if (e.key !== 'Escape') return
  if (chatFind.open.value) {
    e.preventDefault()
    chatFind.close()
    return
  }

  // The share preview modal owns Escape while it is open: it closes only the
  // preview (share mode stays active) via its own handler, so bail here and let
  // it run rather than tearing down the whole share mode underneath it.
  if (sharePreview.value) return

  if (shareMode.value) {
    e.preventDefault()
    endShareMode()
    return
  }

  const target = e.target
  const editableTarget = target instanceof HTMLInputElement
    || target instanceof HTMLSelectElement
    || (target instanceof HTMLTextAreaElement && !composerRef.value?.isTextareaFocused())
    || (target instanceof HTMLElement && target.isContentEditable && !composerRef.value?.isTextareaFocused())
  if (editableTarget) return

  if (canStop.value) {
    e.preventDefault()
    onComposerStop()
    return
  }

  if (pendingQueue.value.length > 0 && !composerRef.value?.isTextareaFocused()) {
    e.preventDefault()
    popAllPendingIntoComposer()
  }
}

function openChatFind() {
  if (isNewChatLanding.value || forkTransition.value || shareMode.value) return
  chatFind.show()
}

/* ── Lifecycle ─────────────────────────────────────────────────────── */

// One-shot composer prefill carried in history state (the Sessions Hub task
// input navigates here with it). Consumed on draft entry so reload or
// back/forward does not re-apply the text.
function consumeDraftPrefill() {
  const state = window.history.state as Record<string, unknown> | null
  const prefill = typeof state?.prefill === 'string' ? state.prefill : ''
  const skills = readSkillTaskPrefill(state)
  if (!prefill && !skills.length) return
  inputText.value = prefill
  if (skills.length) {
    selectedSkills.value = skills
    persistDraftHistoryState()
  }
  landingPrefilled.value = true
  // A Sessions Hub "Start task" hand-off also asks the draft to send the
  // prefill in one step; the actual flush waits for the subscription in onMounted.
  if (state?.autosend === true && !skills.length) {
    pendingAutoSend.value = prefill
    pendingAutoSendSessionKey.value = sessionKey.value
  }
  try {
    window.history.replaceState({ ...window.history.state, prefill: undefined, autosend: undefined, selectedSkillPrefill: undefined }, '')
  } catch { /* ignore */ }
}

function scopedDraftFromHistoryState(
  state: Record<string, unknown> | null,
): ScopedDraftHistoryState | null {
  if (
    typeof state?.draftSessionKey !== 'string'
    || typeof state.draftAgentId !== 'string'
    || typeof state.draftProjectId !== 'string'
  ) return null
  return {
    sessionKey: state.draftSessionKey,
    agentId: state.draftAgentId,
    projectId: state.draftProjectId,
    hasAttachments: state.draftHasAttachments === true,
  }
}

function persistDraftHistoryState() {
  if (props.embedded) return
  if (!isDraftRoute() || !sessionKey.value) return
  try {
    const state = window.history.state as Record<string, unknown> | null
    const agentId = draftAgentId()
    const projectId = readProjectFromUrl()
    const hasAttachments = pendingAttachments.value.length > 0
    if (
      state?.draftSessionKey === sessionKey.value
      && state.draftAgentId === agentId
      && state.draftProjectId === projectId
      && state.draftHasAttachments === hasAttachments
    ) return
    window.history.replaceState({
      ...state,
      draftSessionKey: sessionKey.value,
      draftAgentId: agentId,
      draftProjectId: projectId,
      draftHasAttachments: hasAttachments,
    }, '')
  } catch { /* ignore */ }
}

function canChangeDraftProject(): boolean {
  return isDraftRoute()
    && !workbenchSessionPreparing.value
    && pendingSessionIntent.value === 'new_chat'
    && gatewayAccess.canChooseProject
    && !sessionHasActiveWork.value
    && !goalBusy.value
    && !planModeBusy.value
    && !modelRoutingSettingsBusy.value
    && pendingQueue.value.length === 0
}

function cancelDraftProjectChoice() {
  draftProjectChoice = null
  projectPickerOpen.value = false
  projectBindingBusy.value = false
}

function draftProjectChoiceIsCurrent(choice: DraftProjectChoice): boolean {
  return draftProjectChoice === choice
    && !chatViewDisposed
    && canChangeDraftProject()
    && sessionKey.value === choice.sessionKey
    && draftAgentId() === choice.agentId
    && gatewayAccess.subscriptionEpoch === choice.connectionEpoch
    && (readProjectFromUrl() === choice.projectId
      || (choice.target !== undefined && readProjectFromUrl() === (choice.target?.id || '')))
}

function beginDraftProjectChoice(): DraftProjectChoice | null {
  if (projectBindingBusy.value || !canChangeDraftProject()) return null
  const choice: DraftProjectChoice = {
    sessionKey: sessionKey.value,
    agentId: draftAgentId(),
    projectId: readProjectFromUrl(),
    connectionEpoch: gatewayAccess.subscriptionEpoch,
  }
  draftProjectChoice = choice
  projectBindingBusy.value = true
  // Choosing a directory is an explicit draft edit.
  cancelActiveProjectValidation()
  return choice
}

function applyDraftProjectChoice(choice: DraftProjectChoice) {
  if (choice.target) activeProjectWorkspace.beginProjectDraft(choice.target)
  else activeProjectWorkspace.clearDraft()
  persistDraftHistoryState()
}

async function commitDraftProjectChoice(
  choice: DraftProjectChoice,
  workspace: ActiveProjectWorkspaceSnapshot | null,
) {
  if (!draftProjectChoiceIsCurrent(choice)) return
  choice.target = workspace
  const committed = await replaceDraftProject(workspace?.id || null)
  if (!draftProjectChoiceIsCurrent(choice)) return
  if (!committed) throw new Error('Project navigation did not complete.')
  // Until navigation succeeds, the original route still owns its hydration.
  // Cancelling the picker or a failed choice must let that draft finish loading.
  draftProjectHydration.invalidate()
  applyDraftProjectChoice(choice)
  await nextTick()
}

async function chooseProjectPath(path: string) {
  projectPickerOpen.value = false
  const choice = draftProjectChoice
  if (!choice || !draftProjectChoiceIsCurrent(choice)) return
  try {
    const trusted = await confirm({
      title: t('workspaces.trustTitle'),
      body: t('workspaces.trustBody', { path }),
      primaryLabel: t('workspaces.trustConfirm'),
      primaryClass: 'btn--primary',
    })
    if (!trusted || !draftProjectChoiceIsCurrent(choice)) return
    const workspace = await projectWorkspaces.openWorkspace(path)
    if (!workspace || !draftProjectChoiceIsCurrent(choice)) return
    await commitDraftProjectChoice(choice, activeSnapshot(workspace))
  } catch (cause) {
    if (!draftProjectChoiceIsCurrent(choice)) return
    const detail = cause instanceof Error ? cause.message : String(cause)
    pushToast(t('workspaces.openFailed', { error: detail }), { tone: 'warn' })
  } finally {
    if (draftProjectChoice === choice) cancelDraftProjectChoice()
  }
}

function openProjectPicker() {
  if (!beginDraftProjectChoice()) return
  projectPickerOpen.value = true
}

// Expert/team entry. Two affordances land here: the landing chooser and the
// clickable mounted-expert chip, so the picker is reachable from an existing
// conversation as well. Choosing then opens a new draft instead of rewriting the
// current history entry (see chooseExpertAgent).
//
// The clicked affordance travels with the emit so the picker can anchor its
// popover to that exact button rather than centering a modal.
function openExpertPicker(anchor: HTMLElement | null = null) {
  if (!canChooseExpert.value) {
    // The capability is negotiated asynchronously and drops while the gateway
    // reconnects; a click in that window used to do nothing at all. Always say
    // why the picker did not open instead of returning silently, and never open
    // the dialog while its load path cannot work.
    pushToast(t('chat.expertPicker.gatewayConnecting'), { tone: 'info' })
    return
  }
  expertPickerAnchor.value = anchor
  expertPickerOpen.value = true
}

// Footer hand-off from the picker: the full catalog lives on the market's expert
// board, so close the popover and route there with the board preselected.
function browseExpertMarket() {
  expertPickerOpen.value = false
  void Promise.resolve(router.push({ path: '/market', query: { kind: 'expert' } })).catch(() => {})
}

// The dialog is v-if'd on the same capability: if it disappears while open (the
// gateway dropped its methods mid-flight) the user sees the reason instead of a
// modal that vanishes on its own.
watch(canChooseExpert, available => {
  if (available || !expertPickerOpen.value) return
  expertPickerOpen.value = false
  pushToast(t('chat.expertPicker.gatewayConnecting'), { tone: 'info' })
})

// The picker emits the resolved agent id (already activated, or activated on
// demand through the existing market.install). Switch the draft to it and refresh
// the mounted-expert roster so the profession title reflects a just-activated agent.
//
// Replace only on the draft route itself, where there is no conversation to lose.
// From a mounted conversation the switch pushes a new draft on top of the history
// so Back returns to the session the picker was opened from; replacing there used
// to swallow that history entry.
async function chooseExpertAgent(agentId: string) {
  expertPickerOpen.value = false
  if (!agentId) return
  goToDraft({ agentId, replace: isDraftRoute() })
  await mountedExpert.refresh()
}

async function closeProjectDraft() {
  const choice = beginDraftProjectChoice()
  if (!choice) return
  try {
    await commitDraftProjectChoice(choice, null)
  } catch (cause) {
    if (!draftProjectChoiceIsCurrent(choice)) return
    const detail = cause instanceof Error ? cause.message : String(cause)
    pushToast(t('workspaces.openFailed', { error: detail }), { tone: 'warn' })
  } finally {
    if (draftProjectChoice === choice) cancelDraftProjectChoice()
  }
}

async function validateActiveProjectBeforeSend(): Promise<string | null> {
  const key = sessionKey.value
  const deadlineAt = Date.now() + 7_000
  cancelActiveProjectValidation()
  const controller = new AbortController()
  activeProjectValidationController = controller
  let workspaceId = boundWorkspaceId.value
  try {
    if (
      !workspaceId
      && activeWorkspaceStatus.value === 'error'
    ) {
      const recovered = await retrySessionMetadata({
        timeoutMs: Math.max(1, deadlineAt - Date.now()),
        signal: controller.signal,
      })
      if (!recovered) {
        if (!controller.signal.aborted && sessionKey.value === key) {
          pushToast(t('workspaces.activeProjectBlocksSending'), { tone: 'warn' })
        }
        return activeWorkspaceSendBlockedReason.value || 'error'
      }
      workspaceId = boundWorkspaceId.value
    }
    if (!workspaceId) return activeWorkspaceSendBlockedReason.value
    if (!gatewayAccess.canManageProjectWorkspaces) {
      return activeWorkspaceSendBlockedReason.value
    }
    const workspaces = await projectWorkspaces.loadWorkspaces({
      timeoutMs: Math.max(1, deadlineAt - Date.now()),
      signal: controller.signal,
      fresh: true,
    })
    if (controller.signal.aborted || activeProjectValidationController !== controller
      || sessionKey.value !== key || boundWorkspaceId.value !== workspaceId) {
      return activeWorkspaceSendBlockedReason.value || 'resolving'
    }
    const workspace = workspaces.find(item => item.id === workspaceId) || null
    activeProjectWorkspace.applyWorkspaceRefresh(
      workspace ? activeSnapshot(workspace) : null,
    )
  } catch {
    if (
      !controller.signal.aborted
      && sessionKey.value === key
      && boundWorkspaceId.value === workspaceId
    ) {
      activeProjectWorkspace.failWorkspaceRefresh()
    }
    // A cancelled/superseded read must not turn a retained ready presentation
    // into a successful preflight result for the departed operation.
    return controller.signal.aborted ? 'resolving' : 'error'
  } finally {
    if (activeProjectValidationController === controller) {
      activeProjectValidationController = null
    }
  }
  return activeWorkspaceSendBlockedReason.value
}

function draftProjectHydrationIsCurrent(
  generation: number,
  workspaceId: string | null,
): boolean {
  return draftProjectHydration.isCurrent(generation)
    && isDraftSurface()
    && readProjectFromUrl() === workspaceId
}

async function syncDraftProjectFromRoute(generation: number): Promise<boolean> {
  const deadlineAt = Date.now() + 7_000
  const workspaceId = readProjectFromUrl()
  if (!draftProjectHydrationIsCurrent(generation, workspaceId)) return false
  if (!workspaceId) {
    activeProjectWorkspace.clearDraft()
    return true
  }
  if (!gatewayAccess.canChooseProject) {
    activeProjectWorkspace.clearDraft()
    freshTaskDraft.requestFreshTask(draftAgentId())
    goToDraft({
      agentId: draftAgentId(),
      projectId: null,
      replace: true,
    })
    return true
  }
  const cached = projectWorkspaces.byId.value.get(workspaceId)
  if (cached) {
    activeProjectWorkspace.beginProjectDraft(activeSnapshot(cached))
    return true
  }
  activeProjectWorkspace.beginUnknownProjectDraft(workspaceId)
  const controller = draftProjectHydration.createController(generation)
  if (!controller) return false
  try {
    if (!draftProjectHydrationIsCurrent(generation, workspaceId)) return false
    await projectWorkspaces.loadWorkspaces({
      timeoutMs: Math.max(1, deadlineAt - Date.now()),
      signal: controller.signal,
    })
    if (!draftProjectHydrationIsCurrent(generation, workspaceId)) return false
    const workspace = projectWorkspaces.byId.value.get(workspaceId)
    if (workspace) {
      activeProjectWorkspace.beginProjectDraft(activeSnapshot(workspace))
    } else {
      activeProjectWorkspace.beginUnknownProjectDraft(workspaceId)
    }
  } catch (cause) {
    if (!draftProjectHydrationIsCurrent(generation, workspaceId)) return false
    activeProjectWorkspace.failWorkspaceRefresh()
    const detail = cause instanceof Error ? cause.message : String(cause)
    pushToast(t('workspaces.loadFailed', { error: detail }), { tone: 'warn' })
  } finally {
    draftProjectHydration.complete(generation, controller)
  }
  return true
}

// Reset to a clean draft for the agent requested by the draft route. The
// provisional key stays out of the URL and storage until the first send.
function enterDraft() {
  landingPrefilled.value = false
  const agentId = draftAgentId()
  const isFreshDraft = pendingSessionIntent.value === 'new_chat'
    && messages.value.length === 0
    && !isStreaming.value
    && agentIdFromSessionKey(sessionKey.value) === agentId
  if (!isFreshDraft) startDraftSession(agentId)
  consumeDraftPrefill()
  if (isDesktopViewport.value) {
    composerRef.value?.focusTextarea({ preserveFocus: !landingPrefilled.value })
  }
}

let chatViewActive = false
let initialDraftRouteMayCanonicalize = true
if (!props.embedded) onBeforeRouteLeave(() => {
  workbenchPreparationNavigationEpoch += 1
  // A lazy destination has not updated route.fullPath yet. Once the operator
  // leaves, late draft bootstrap must not replace that pending navigation.
  initialDraftRouteMayCanonicalize = false
})

function bindBottomIntersectionObserver() {
  bottomIntersectionObserver?.disconnect()
  bottomIntersectionObserver = null
  if (
    typeof IntersectionObserver === 'undefined'
    || !threadRef.value
    || !bottomSentinelRef.value
  ) return
  const epoch = scrollEpoch.value
  const key = sessionKey.value
  const thread = threadRef.value
  const sentinel = bottomSentinelRef.value
  bottomIntersectionObserver = new IntersectionObserver((entries) => {
    if (
      epoch !== scrollEpoch.value
      || key !== sessionKey.value
      || threadRef.value !== thread
      || bottomSentinelRef.value !== sentinel
    ) return
    const bottomGap = threadDistanceFromEnd(thread)
    if (
      entries.some(entry => entry.isIntersecting)
      && bottomGap <= LIVE_EDGE_EPSILON_PX
      && !readerMovingAway
      && !historyNavigationScrollLock.locked
    ) {
      autoScroll.value = true
    }
  }, {
    root: thread,
    threshold: 1,
  })
  bottomIntersectionObserver.observe(sentinel)
}

onMounted(async () => {
  chatViewActive = true
  chatViewDisposed = false
  // A native scrollbar drag can finish outside the thread element. Keep the
  // source-less pointer marker from leaking into a later navigation gesture.
  window.addEventListener('pointerup', onThreadPointerEnd)
  window.addEventListener('pointercancel', onThreadPointerEnd)
  bindBottomIntersectionObserver()
  const initialRouteFullPath = route.fullPath
  const initialHistoryState = window.history.state as Record<string, unknown> | null
  const hasExplicitDraftPrefill = (typeof initialHistoryState?.prefill === 'string'
    && initialHistoryState.prefill.length > 0) || readSkillTaskPrefill(initialHistoryState).length > 0
  const scopedDraft = scopedDraftFromHistoryState(initialHistoryState)
  const canRecoverDraft = !hasLegacyNewChatQuery() && !hasExplicitDraftPrefill
  const initialSession = props.embedded ? {
    sessionKey: props.sessionKeyOverride || '', draft: !props.sessionKeyOverride,
    hasUrlSession: false, recoveredDraft: false,
  } : resolveInitialSession({
    recoverDraft: canRecoverDraft,
    scopedDraft,
  })
  const explicitFreshTask = isDraftRoute() && Boolean(
    hasLegacyNewChatQuery()
    || hasExplicitDraftPrefill
    || (
      (readAgentFromUrl() || readProjectFromUrl())
      && !scopedDraft
      && !initialSession.recoveredDraft
    ),
  )
  if (explicitFreshTask) draftPersistence.discardRecentDraft()
  // Initialize session key. Without an explicit ?session= the view opens as a
  // draft, except for the one most-recent non-empty draft recovered on a cold
  // /chat/new entry. Explicit new-task handoffs always remain clean.
  sessionKey.value = initialSession.sessionKey
  let initialDraftProjectGeneration: number | null = null
  let initialAutoSendSnapshot: {
    text: string
    revision: number
    attachments: Attachment[]
  } | null = null
  if (initialSession.draft && !props.embedded) {
    pendingSessionIntent.value = 'new_chat'
    initialDraftProjectGeneration = draftProjectHydration.begin()
    // Apply the hand-off before any asynchronous project/live work. A later
    // completion must never overwrite text the operator typed while waiting.
    consumeDraftPrefill()
    if (pendingAutoSend.value) {
      initialAutoSendSnapshot = {
        text: pendingAutoSend.value,
        revision: composerRevision.value,
        attachments: [...pendingAttachments.value],
      }
    }
  } else if (initialSession.sessionKey) {
    activeProjectWorkspace.beginSessionResolution(initialSession.sessionKey)
    persistSession(sessionKey.value, {
      updateRoute: initialSession.recoveredDraft,
      source: 'chatView.initialSession',
    })
  }

  // Load elevated mode
  loadElevatedMode()

  unsubs.push(sandboxRuntime.onPreferenceChanged(
    payload => applyRunModePreferenceChanged(payload),
  ))

  // Register event handlers before sessions.messages.subscribe can replay
  // buffered events, then start the two critical phases before any optional
  // config, usage, slash-command, or project-list RPC can enter the Gateway's
  // serialized dispatch queue.
  unsubs.push(chatRpcSubscriptions.subscribe())
  unsubs.push(chatApprovals.subscribe())
  unsubs.push(chatSessionRouting.subscribe())
  unsubs.push(chatPlans.subscribe())
  const sessionBootstrap = startSessionBootstrap({
    includeHistory: !initialSession.draft,
  })
  if (props.embedded && !initialSession.sessionKey) {
    // An unopened child has no read lease. Release optional metadata admission
    // now; a real bootstrap starts only after the first explicit send.
    releaseOptionalRpcAdmission?.()
    releaseOptionalRpcAdmission = null
    startPostBootstrapMetadata()
  }
  const initialDraftProjectSync = initialDraftProjectGeneration === null
    ? Promise.resolve(true)
    : sessionBootstrap.live.then(() =>
        syncDraftProjectFromRoute(initialDraftProjectGeneration!),
      )

  // The entire dock can grow through attachments, pending work, and textarea
  // autoresize. Publish its real height locally so the thread always reserves
  // exactly enough clearance for the floating surface.
  const composerDock = composerRef.value?.composerElement()?.parentElement ?? null
  if (composerDock && typeof ResizeObserver !== 'undefined') {
    let reservedHeight = -1
    const publishComposerDockHeight = () => {
      const height = Math.ceil(composerDock.getBoundingClientRect().height)
      if (height === lastComposerDockHeight && height === reservedHeight) return
      // Chromium applies a ResizeObserver-driven custom property on the next
      // layout cycle. During expansion, reserve one measured growth step ahead
      // so the dock cannot outgrow the viewport clearance before that cycle.
      // During retraction the previously published (larger) height is safe.
      const growth = lastComposerDockHeight < 0
        ? 0
        : Math.max(0, height - lastComposerDockHeight)
      lastComposerDockHeight = height
      reservedHeight = height + growth
      chatRootRef.value?.style.setProperty('--composer-dock-h', `${reservedHeight}px`)
      // A batch of attachments can grow the dock in a single layout. Recheck
      // next frame even if ResizeObserver has no further size change to report,
      // so the temporary expansion guard does not become a permanent gap.
      if (growth > 0 && composerDockSettleFrame === null) {
        composerDockSettleFrame = requestAnimationFrame(() => {
          composerDockSettleFrame = null
          publishComposerDockHeight()
        })
      }
    }
    composerDockResizeObserver = new ResizeObserver(publishComposerDockHeight)
    composerDockResizeObserver.observe(composerDock)
    publishComposerDockHeight()
  }

  // Automatic entry preserves focus in overlays and their invoking controls.
  if (isDesktopViewport.value && !props.embedded) {
    composerRef.value?.focusTextarea({ preserveFocus: !explicitFreshTask })
  }

  if (initialDraftProjectGeneration !== null) {
    const synced = await initialDraftProjectSync
    if (synced && initialDraftRouteMayCanonicalize && shouldCanonicalizeInitialDraftRoute({
      disposed: chatViewDisposed,
      initialFullPath: initialRouteFullPath,
      currentFullPath: route.fullPath,
      currentPathIsDraft: isDraftRoute(),
      hasLegacyNewChatQuery: hasLegacyNewChatQuery(),
    })) {
      goToDraft({ replace: true })
    }
  }

  // Sessions Hub "Start task" hand-off: send the prefilled draft in one step.
  // Wait for the subscription first so the first turn streams into this view
  // rather than being missed before sessions.messages.subscribe registers.
  if (pendingAutoSend.value && initialAutoSendSnapshot) {
    const text = initialAutoSendSnapshot.text
    const autoSendSessionKey = sessionKey.value
    const autoSendGeneration = sessionBootstrap.generation
    const subscription = await sessionBootstrap.live
    pendingAutoSend.value = ''
    const composerUnchanged = autoSendDraftIsUnchanged(
      text,
      inputText.value,
      initialAutoSendSnapshot.attachments,
      pendingAttachments.value,
      initialAutoSendSnapshot.revision,
      composerRevision.value,
    )
    if (
      !chatViewDisposed
      && sessionKey.value === autoSendSessionKey
      && isSessionBootstrapCurrent(autoSendGeneration, autoSendSessionKey)
      && subscription.authoritative
      && livePhase.value === 'ready'
      && composerUnchanged
    ) {
      sendAutomaticInput()
    } else {
      // Fail closed: the Sessions Hub hand-off remains an editable draft. The
      // inline live-recovery state owns retry and explains why sending paused.
      composerRef.value?.focusTextarea()
    }
  }
})

watch(
  () => [sessionKey.value, bottomSentinelRef.value] as const,
  () => {
    void nextTick(bindBottomIntersectionObserver)
  },
  { flush: 'post' },
)

onUnmounted(() => {
  chatSend.dispose()
  cancelDraftProjectChoice()
  window.removeEventListener('pointerup', onThreadPointerEnd)
  window.removeEventListener('pointercancel', onThreadPointerEnd)
  chatRouteHeaderRegistration.release()
  releaseAssistantActivitySession(activityOwner)
  chatViewActive = false
  if (!props.embedded) appStore.setChatLivePhase('idle')
  chatViewDisposed = true
  forkTransitionLifetime.dispose()
  forkTransition.value = null
  draftProjectHydration.invalidate()
  cancelSessionBootstrap()
  conversationSessionRuntime.dispose()
  pendingSessionOptionalReads = null
  pendingFeatureToggleRefresh = false
  cancelActiveProjectValidation()
  clearExecutionDockHideTimer()
  unsubs.forEach(fn => fn())
  unsubs = []
  cleanupPendingQueue()
  cleanupHistory()
  cleanupSessionArtifacts()
  cleanupStream()
  cleanupCompaction()
  cleanupVoiceInput()
  chatApprovals.cleanup()
  if (composerDockResizeObserver) {
    composerDockResizeObserver.disconnect()
    composerDockResizeObserver = null
  }
  bottomIntersectionObserver?.disconnect()
  bottomIntersectionObserver = null
  if (composerDockSettleFrame !== null) {
    cancelAnimationFrame(composerDockSettleFrame)
    composerDockSettleFrame = null
  }
  cancelInitialSessionPin()
  cancelVirtualScroll()
  if (threadRef.value) clearProgrammaticScroll(threadRef.value)
  clearPendingComposerScrollIntent()
  chatRootRef.value?.style.removeProperty('--composer-dock-h')
  // Drop any live share-preview object URL so the blob can be reclaimed.
  if (sharePreview.value) {
    URL.revokeObjectURL(sharePreview.value.url)
    sharePreview.value = null
  }
})

useDocumentEvent('paste', onDocumentPaste, true)
useDocumentEvent('keydown', onDocumentKeydown)

// Watch for route changes
watch(() => route.query.session, async (newSession) => {
  if (props.embedded) return
  const transition = forkTransition.value
  if (transition) {
    const handoffAction = forkRouteHandoffAction(newSession, transition)
    if (handoffAction === 'returning') {
      forkTransition.value = {
        ...transition,
        targetKey: transition.parentKey,
        phase: 'returning',
        errorReason: undefined,
      }
    } else if (handoffAction === 'clear') {
      clearForkTransition(transition.generation)
    }
  }
  if (newSession && typeof newSession === 'string') {
    recordSessionNavigationDiag('route.query.session', {
      from: sessionKey.value,
      to: newSession,
      routeSession: newSession,
    })
    await switchToSession(newSession)
  }
})

watch(() => props.sessionKeyOverride, async key => {
  if (!props.embedded || preparingHostSession.value || !key || key === sessionKey.value) return
  await switchToSession(key)
})

// A route switch briefly retains the parent's terminal history status. Require
// the history composable to bind to the child key before treating `ready` as
// hand-off completion, otherwise the preview would disappear one tick early.
watch(
  () => [
    sessionKey.value,
    historySessionKey.value,
    historyState.value.initialLoadStatus,
  ] as const,
  ([activeKey, loadedKey, status]) => {
    const transition = forkTransition.value
    if (
      !transition
      || transition.phase === 'creating'
      || !transition.targetKey
      || activeKey !== transition.targetKey
      || loadedKey !== transition.targetKey
    ) return
    if (status === 'ready') {
      clearForkTransition(transition.generation)
    } else if (status === 'error') {
      failForkTransition(
        transition.generation,
        'history',
        new Error('Child history failed to load'),
      )
    }
  },
)

watch(
  () => [sessionKey.value, livePhase.value] as const,
  ([activeKey, phase]) => {
    const transition = forkTransition.value
    if (
      transition?.phase !== 'creating'
      && transition?.targetKey === activeKey
      && phase === 'degraded'
    ) {
      failForkTransition(
        transition.generation,
        'live',
        new Error('Child live subscription unavailable'),
      )
    }
  },
)

// Entering the draft route resets to a clean draft for the requested agent.
watch(() => [route.path, route.query.agent, route.query.project], async () => {
  if (props.embedded) return
  if (
    draftProjectChoice
    && draftProjectChoice.target !== undefined
    && draftProjectChoiceIsCurrent(draftProjectChoice)
    && readProjectFromUrl() === (draftProjectChoice.target?.id || '')
  ) return
  draftProjectHydration.invalidate()
  if (!isDraftRoute()) return
  artifactImageLightbox.close()
  // Retire the previous session before optional project I/O. The shared view
  // already renders /chat/new here; retaining its old key would also admit
  // that session's delayed live events, history, and subscription snapshots.
  enterDraft()
  const generation = draftProjectHydration.begin()
  if (!await syncDraftProjectFromRoute(generation)) return
  if (!draftProjectHydration.isCurrent(generation) || !isDraftRoute()) return
})

watch(inputText, (value) => {
  if (value.length > 0) {
    persistDraftHistoryState()
  }
}, { flush: 'sync' })

watch(() => pendingAttachments.value.length, () => {
  persistDraftHistoryState()
}, { flush: 'sync' })


// Explicit new-task actions must reset even when navigation targets the exact
// draft URL already on screen (for example, clicking the same project pencil).
watch(freshTaskDraft.request, request => {
  if (props.embedded) return
  if (!request) return
  cancelDraftProjectChoice()
  draftProjectHydration.invalidate()
  landingPrefilled.value = false
  // Clear before changing sessionKey. The draft watcher then observes an empty
  // outgoing composer and cannot recreate the discarded recovery pointer.
  inputText.value = ''
  draftPersistence.clearDraft(sessionKey.value)
  if (request.workspaceId && gatewayAccess.canChooseProject) {
    const workspace = projectWorkspaces.byId.value.get(request.workspaceId)
    if (workspace) {
      activeProjectWorkspace.beginProjectDraft(activeSnapshot(workspace))
    } else {
      activeProjectWorkspace.beginUnknownProjectDraft(request.workspaceId)
    }
  } else {
    activeProjectWorkspace.clearDraft()
  }
  startDraftSession(request.agentId)
  if (isDesktopViewport.value) composerRef.value?.focusTextarea()
})

watch(
  () => [
    sessionKey.value,
    route.fullPath,
    gatewayAccess.subscriptionEpoch,
    gatewayAccess.canChooseProject,
    pendingSessionIntent.value,
    sessionHasActiveWork.value,
    goalBusy.value,
    planModeBusy.value,
    modelRoutingSettingsBusy.value,
    pendingQueue.value.length,
  ],
  () => {
    if (draftProjectChoice && !draftProjectChoiceIsCurrent(draftProjectChoice)) {
      cancelDraftProjectChoice()
    }
  },
  { flush: 'sync' },
)

watch(projectWorkspaces.workspaces, workspaces => {
  if (!gatewayAccess.canManageProjectWorkspaces) return
  // A reconnect clears the catalog before its next successful load. That
  // temporary empty value is not evidence that the bound project was removed.
  if (!projectWorkspaces.hasLoaded.value) return
  const workspaceId = boundWorkspaceId.value
  if (!workspaceId) return
  const workspace = workspaces.find(item => item.id === workspaceId) || null
  activeProjectWorkspace.applyWorkspaceRefresh(
    workspace ? activeSnapshot(workspace) : null,
  )
})

watch(
  () => gatewayAccess.canChooseProject,
  allowed => {
    if (allowed) return
    projectPickerOpen.value = false
    if (!isDraftRoute() || !readProjectFromUrl()) return
    activeProjectWorkspace.clearDraft()
    freshTaskDraft.requestFreshTask(draftAgentId())
    goToDraft({
      agentId: draftAgentId(),
      projectId: null,
      replace: true,
    })
  },
)

// Legacy ?newChat=1 / ?new=1 links land on the draft route, then the params disappear.
watch(() => [route.query.newChat, route.query.new], () => {
  if (props.embedded) return
  if (hasLegacyNewChatQuery()) goToDraft({ replace: true })
})

type SessionOptionalReadRequest = {
  key: string
  artifactMode: 'load' | 'reconnect'
  forceAnnotations: boolean
}

let pendingSessionOptionalReads: SessionOptionalReadRequest | null = null
let pendingFeatureToggleRefresh = false

function flushSessionOptionalReads() {
  if (!optionalSessionRpcAllowed.value) return
  if (chatViewDisposed || !gatewayAccess.isAvailable) return
  if (pendingFeatureToggleRefresh) {
    pendingFeatureToggleRefresh = false
    // A late first Hello can replace the pre-connection bootstrap generation.
    // Its retired callback must not strand metadata: the same open gate can
    // initialize it once, then later Hellos only refresh it (including drafts).
    if (postBootstrapMetadataStarted) void loadFeatureToggles()
    else startPostBootstrapMetadata()
  }
  const pending = pendingSessionOptionalReads
  pendingSessionOptionalReads = null
  if (
    !pending
    || chatViewDisposed
    || pending.key !== sessionKey.value
  ) return
  if (pending.key && pendingSessionIntent.value !== 'new_chat') {
    void (pending.artifactMode === 'reconnect'
      ? loadSessionArtifactsAfterReconnect()
      : loadSessionArtifacts())
  }
  if (pending.key && (promptAnnotationsEnabled.value || officePromptAnnotationsEnabled.value)) {
    void artifactPromptAnnotationsStore.load(
      pending.key,
      pending.forceAnnotations ? { force: true } : undefined,
    )
  }
}

function scheduleSessionOptionalReads(request: SessionOptionalReadRequest) {
  const existing = pendingSessionOptionalReads
  pendingSessionOptionalReads = existing?.key === request.key
    ? {
        key: request.key,
        artifactMode: existing.artifactMode === 'reconnect'
          ? 'reconnect'
          : request.artifactMode,
        forceAnnotations: existing.forceAnnotations || request.forceAnnotations,
      }
    : request
  flushSessionOptionalReads()
}

// `startSessionBootstrap()` closes this gate only after subscribe/snapshot are
// queued. A pre-flush session watcher can otherwise enqueue optional reads in
// front of B's subscribe on a legacy serial Gateway.
watch(optionalSessionRpcAllowed, admitted => {
  if (admitted) flushSessionOptionalReads()
}, { flush: 'sync' })

watch(sessionKey, () => {
  pendingForkBeforeMessageId.value = null
  chatMessageActions.discardEditRestorePoint()
  // Retire any in-flight page walk and clear the old Session before starting
  // the new one, so a late response cannot leak deliverables across tabs/routes.
  resetSessionArtifacts()
  if (shareMode.value) endShareMode()
  deliverablesOpen.value = false
  scheduleSessionOptionalReads({
    key: sessionKey.value,
    artifactMode: 'load',
    forceAnnotations: false,
  })
})

// Hello refreshes method capabilities on reconnect. Retry the durable index
// for the current Session then; older gateways simply remain on history/live.
watch(() => gatewayAccess.availability, (state, previous) => {
  if (state !== 'available' || previous === 'available') return
  pendingFeatureToggleRefresh = true
  if (
    sessionKey.value
    && pendingSessionIntent.value !== 'new_chat'
  ) {
    scheduleSessionOptionalReads({
      key: sessionKey.value,
      artifactMode: 'reconnect',
      forceAnnotations: true,
    })
  } else {
    flushSessionOptionalReads()
  }
})

watch(shareableMessageCount, (count) => {
  if (count === 0 && shareMode.value) endShareMode()
})

// Router-led turns hold the live answer/activity reveal back for [MIN,MAX] ms,
// then mount a block of content at once. Re-pin the thread on that reveal so it
// lands at the bottom instead of below the fold.
watch(answerRevealOpen, (open) => {
  if (open && autoScroll.value) scrollToBottom()
})

// An approval/clarify interrupt is a user-blocking control, not answer content.
// Reveal it immediately, re-pin the live edge, and keep it outside the
// collapsible activity surface so it cannot disappear while the backend waits.
watch(
  () => visiblePendingInterruptKeys.value,
  (keys, previousKeys = []) => {
    if (!keys.some(key => !previousKeys.includes(key))) return
    revealNow()
    autoScroll.value = true
    scrollToBottom()
  },
  { flush: 'post' },
)
</script>

<style scoped src="../styles/chat-assistant-row.css"></style>
<style scoped src="../styles/chat-view.css"></style>

<style scoped>
.chat-find-context {
  display: flex;
  width: var(--chat-col);
  margin-inline: auto;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) 0;
  color: var(--text-muted);
  font-size: var(--fs-xs);
}
.chat-find-context button {
  flex-shrink: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  cursor: pointer;
}

/* No shared sr-only utility exists in this repo (each component scopes its
   own), so the completion announcer's clip-out lives here: zero visual
   footprint, still exposed to assistive tech. */
.chat-turn-settled-announcer {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.chat-bottom-sentinel {
  width: 100%;
  height: 1px;
  pointer-events: none;
}
</style>
