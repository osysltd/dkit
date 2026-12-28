// applies the monitor-mode patch to a gen4m tree: node patch.js <dir>
const fs=require('fs'),path=require('path');const root=process.argv[2];
const ed=(f,pairs)=>{const p=path.join(root,f);let s=fs.readFileSync(p,'utf8').replace(/\r\n/g,'\n');for(const [a,b] of pairs){const n=s.split(a).length-1;if(n!==1)throw new Error(f+': '+n+' matches for: '+a.slice(0,80));s=s.replace(a,()=>b)}fs.writeFileSync(p,s);console.log('ok',f)};
ed('Makefile',[
["ccflags-y += -DSOC2_1X1\n","ccflags-y += -DSOC2_1X1\nCONFIG_MTK_WIFI_SNIFFER_RADIOTAP=y\n"],
["    ccflags-y += -DCFG_SUPPORT_PDMA_SCATTER\n","ifeq ($(CONFIG_MTK_WIFI_CONNAC2X), y)\n    ccflags-y += -DCFG_SUPPORT_PDMA_SCATTER\nendif\n"]]);
ed('chips/common/cmm_asic_connac.c',[
["		nic_rxd_v1_check_wakeup_reason;\n#endif /* CFG_SUPPORT_WAKEUP_REASON_DEBUG */\n","		nic_rxd_v1_check_wakeup_reason;\n#endif /* CFG_SUPPORT_WAKEUP_REASON_DEBUG */\n#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP\n	prRxDescOps->nic_rxd_fill_radiotap = nic_rxd_v1_fill_radiotap;\n#endif\n"]]);
ed('include/nic/nic_rxd_v1.h',[
["uint8_t nic_rxd_v1_get_HdrTrans(\n	void *prRxStatus);\n","uint8_t nic_rxd_v1_get_HdrTrans(\n	void *prRxStatus);\n#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP\nuint8_t nic_rxd_v1_fill_radiotap(\n	struct ADAPTER *prAdapter,\n	struct SW_RFB *prSwRfb);\n#endif\n"]]);
ed('nic/nic_rxd_v1.c',[['#include "precomp.h"\n','#include "precomp.h"\n#include "radiotap.h"\n']]);
fs.appendFileSync(path.join(root,'nic/nic_rxd_v1.c'),`
#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP
/* Monitor mode for CONNAC 1.x: describe one received frame for radiotap.c.
 * The frame is RXD, optional groups 4/1/2/3, optional 2 byte pad, 802.11.
 */
uint8_t nic_rxd_v1_fill_radiotap(
	struct ADAPTER *prAdapter,
	struct SW_RFB *prSwRfb)
{
	struct RX_CTRL *prRxCtrl = &prAdapter->rRxCtrl;
	struct HW_MAC_RX_DESC *prRxStatus =
		(struct HW_MAC_RX_DESC *)prSwRfb->prRxStatus;
	struct HW_MAC_RX_STS_GROUP_2 *prGroup2 = NULL;
	struct HW_MAC_RX_STS_GROUP_3 *prGroup3 = NULL;
	struct IEEE80211_RADIOTAP_INFO *prInfo = prSwRfb->prRadiotapInfo;
	uint32_t u4Offset = prAdapter->chip_info->rxd_size;
	uint32_t u4ByteCnt = HAL_RX_STATUS_GET_RX_BYTE_CNT(prRxStatus);
	uint32_t u4V0, u4V1;
	uint8_t ucGroupVLD;

	/* the frame was turned into 802.3, the 802.11 header is lost */
	if (HAL_RX_STATUS_IS_HEADER_TRAN(prRxStatus))
		return FALSE;

	ucGroupVLD = (uint8_t)HAL_RX_STATUS_GET_GROUP_VLD(prRxStatus);
	if (ucGroupVLD & BIT(RX_GROUP_VLD_4))
		u4Offset += sizeof(struct HW_MAC_RX_STS_GROUP_4);
	if (ucGroupVLD & BIT(RX_GROUP_VLD_1))
		u4Offset += sizeof(struct HW_MAC_RX_STS_GROUP_1);
	if (ucGroupVLD & BIT(RX_GROUP_VLD_2)) {
		prGroup2 = (struct HW_MAC_RX_STS_GROUP_2 *)
			((uint8_t *)prRxStatus + u4Offset);
		u4Offset += sizeof(struct HW_MAC_RX_STS_GROUP_2);
	}
	if (ucGroupVLD & BIT(RX_GROUP_VLD_3)) {
		prGroup3 = (struct HW_MAC_RX_STS_GROUP_3 *)
			((uint8_t *)prRxStatus + u4Offset);
		u4Offset += sizeof(struct HW_MAC_RX_STS_GROUP_3);
	}
	u4Offset += HAL_RX_STATUS_GET_HEADER_OFFSET(prRxStatus);

	/* 10 bytes: the shortest 802.11 frame (ACK, CTS) */
	if (u4ByteCnt > CFG_RX_MAX_MPDU_SIZE || u4ByteCnt < u4Offset + 10)
		return FALSE;

	kalMemZero(prInfo, sizeof(*prInfo));
	prSwRfb->ucGroupVLD = ucGroupVLD;
	prSwRfb->u2RxByteCount = (uint16_t)u4ByteCnt;

	RX_INC_CNT(prRxCtrl, RX_SNIFFER_LOG_COUNT);

	prInfo->u2VendorLen = (uint16_t)u4Offset;
	prInfo->ucSubNamespace = 1;
	prInfo->u4AmpduRefNum = RX_GET_CNT(prRxCtrl, RX_SNIFFER_LOG_COUNT);
	prInfo->ucFcsErr = HAL_RX_STATUS_IS_FCS_ERROR(prRxStatus);
	prInfo->ucFrag = HAL_RX_STATUS_IS_FRAG(prRxStatus);
	prInfo->ucChanNum = HAL_RX_STATUS_GET_CHNL_NUM(prRxStatus);
	prInfo->ucRfBand = HAL_RX_STATUS_GET_RF_BAND(prRxStatus);
	if (prGroup2)
		prInfo->u4Timestamp = prGroup2->u4Timestamp;

	if (!prGroup3) {
		/* no PHY data: report the lowest OFDM rate */
		prInfo->ucTxMode = TX_RATE_MODE_OFDM;
		prInfo->ucMcs = RX_VT_RX_RATE_6M;
		return TRUE;
	}

	u4V0 = prGroup3->u4RxVector[0];
	u4V1 = prGroup3->u4RxVector[1];
	prInfo->ucTxMode = (u4V0 & RX_VT_RX_MODE_MASK) >> RX_VT_RX_MODE_OFFSET;
	prInfo->ucMcs = (u4V0 & RX_VT_RX_RATE_MASK) >> RX_VT_RX_RATE_OFFSET;
	/* the rate table of the driver has 16 entries */
	if (prInfo->ucTxMode <= TX_RATE_MODE_OFDM)
		prInfo->ucMcs &= RX_VT_RX_RATE_AC_MASK;
	prInfo->ucFrMode = (u4V0 & RX_VT_FR_MODE_MASK) >> RX_VT_FR_MODE_OFFSET;
	prInfo->ucShortGI = (u4V0 & RX_VT_SHORT_GI) ? 1 : 0;
	prInfo->ucSTBC = (u4V0 & RX_VT_STBC_MASK) >> RX_VT_STBC_OFFSET;
	prInfo->ucNess = (u4V0 & RX_VT_NESS_MASK) >> RX_VT_NESS_OFFSET;
	prInfo->ucLDPC = (u4V0 & RX_VT_LDPC) ? 1 : 0;
	prInfo->ucTxopPsNotAllow = (u4V0 & RX_VT_TXOP_PS_NOT_ALLOWED) ? 1 : 0;
	prInfo->ucLdpcExtraOfdmSym =
		(u4V0 & RX_VT_LDPC_EXTRA_OFDM_SYM) ? 1 : 0;
	prInfo->ucBeamFormed = (u4V0 & RX_VT_BEAMFORMED) ? 1 : 0;
	prInfo->ucVhtGroupId =
		(u4V1 & RX_VT_GROUP_ID_MASK) >> RX_VT_GROUP_ID_OFFSET;
	prInfo->ucNsts = ((u4V1 & RX_VT_NSTS_MASK) >> RX_VT_NSTS_OFFSET) + 1;
	prInfo->ucRcpi0 = HAL_RX_STATUS_GET_RCPI0(prGroup3);

	return TRUE;
}
#endif /* CFG_SUPPORT_SNIFFER_RADIOTAP */
`);
ed('nic/nic_rx.c',[["			if ((prSwRfb->ucOFLD) || (prSwRfb->fgHdrTran)) {\n","			if ((prSwRfb->ucOFLD) || (prSwRfb->fgHdrTran)\n#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP\n				|| prGlueInfo->fgIsEnableMon\n#endif\n			) {\n"]]);
ed('nic/radiotap.c',[['		DBGLOG(RX, ERROR, "fill radiotap info fail!\\n");\n','		DBGLOG_LIMITED(RX, WARN, "fill radiotap info fail!\\n");\n']]);
ed('os/linux/gl_kal.c',[
["	u4TxHeadRoomSize = CFG_RADIOTAP_HEADROOM;\n#else\n	u4TxHeadRoomSize = NIC_TX_DESC_AND_PADDING_LENGTH +\n			   prChipInfo->txd_append_size;\n#endif\n","	/* the same buffer may be sent again, keep room for the TXD too */\n	u4TxHeadRoomSize = max_t(uint32_t, CFG_RADIOTAP_HEADROOM,\n		NIC_TX_DESC_AND_PADDING_LENGTH + prChipInfo->txd_append_size);\n#else\n	u4TxHeadRoomSize = NIC_TX_DESC_AND_PADDING_LENGTH +\n			   prChipInfo->txd_append_size;\n#endif\n"],
["	if (ucBssIdx < MAX_BSSID_NUM &&\n		kal_is_skb_gro(prGlueInfo->prAdapter, ucBssIdx)) {","	if (ucBssIdx < MAX_BSSID_NUM &&\n#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP\n		!prGlueInfo->fgIsEnableMon &&\n#endif\n		kal_is_skb_gro(prGlueInfo->prAdapter, ucBssIdx)) {"]]);
ed('os/linux/gl_cfg80211.c',[
["	roamingFsmInit(prAdapter, ucBssIndex);\n#endif /* CFG_SUPPORT_ROAMING */\n\n	ndev->netdev_ops = wlanGetNdevOps();\n","	roamingFsmInit(prAdapter, ucBssIndex);\n#endif /* CFG_SUPPORT_ROAMING */\n\n	/* mtk_uninit_sta_role() made the index of the interface invalid. Without\n	 * a valid one every scan is refused after monitor or AP mode.\n	 */\n	if (aisGetAisBssInfo(prAdapter, ucBssIndex) == NULL)\n		return -1;\n	((struct NETDEV_PRIVATE_GLUE_INFO *)netdev_priv(ndev))->ucBssIdx =\n		ucBssIndex;\n\n	ndev->netdev_ops = wlanGetNdevOps();\n"],
["			break;\n		case NL80211_CHAN_WIDTH_20:\n			ucChannelWidth = CW_20_40MHZ;\n			break;\n		default:\n			return -EFAULT;","			break;\n		case NL80211_CHAN_WIDTH_20_NOHT:\n		case NL80211_CHAN_WIDTH_20:\n			ucChannelWidth = CW_20_40MHZ;\n			break;\n		default:\n			return -EFAULT;"],
["	rStatus = kalIoctl(prGlueInfo, wlanoidSetMonitor,\n		NULL, 0, FALSE, FALSE, TRUE, &u4BufLen);\n\n	return 0;","	rStatus = kalIoctl(prGlueInfo, wlanoidSetMonitor,\n		NULL, 0, FALSE, FALSE, TRUE, &u4BufLen);\n	if (rStatus != WLAN_STATUS_SUCCESS) {\n		DBGLOG(REQ, WARN, \"set monitor failed: 0x%x\\n\", rStatus);\n		return -EIO;\n	}\n\n	return 0;"]]);
ed('common/wlan_oid.c',[
["	struct CMD_MONITOR_SET_INFO *prCmdMonitor;\n","	struct CMD_MONITOR_SET_INFO *prCmdMonitor;\n	uint32_t rStatus;\n"],
["	prCmdMonitor->ucEnable = prGlueInfo->fgIsEnableMon;\n","	kalMemZero(prCmdMonitor, sizeof(struct CMD_MONITOR_SET_INFO));\n	prCmdMonitor->ucEnable = prGlueInfo->fgIsEnableMon;\n"],
["	return wlanSendSetQueryCmd(prAdapter,\n		CMD_ID_SET_MONITOR,","	rStatus = wlanSendSetQueryCmd(prAdapter,\n		CMD_ID_SET_MONITOR,"],
["	kalMemFree(prCmdMonitor, VIR_MEM_TYPE,\n		sizeof(struct CMD_MONITOR_SET_INFO));\n}","	kalMemFree(prCmdMonitor, VIR_MEM_TYPE,\n		sizeof(struct CMD_MONITOR_SET_INFO));\n\n	return rStatus;\n}"]]);
ed('os/linux/gl_wext.c',[
["	/* GeorgeKuo: TODO skip checking in IBSS mode */\n	if (!netif_carrier_ok(prNetDev))\n		return -ENOTCONN;\n\n	rStatus = kalIoctl(prGlueInfo, wlanoidQueryFrequency,","#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP\n	if (prNetDev->ieee80211_ptr && prNetDev->ieee80211_ptr->iftype ==\n		NL80211_IFTYPE_MONITOR) {\n		prIwFreq->m = prGlueInfo->ucPriChannel; /* channel number */\n		prIwFreq->e = 0;\n		return 0;\n	}\n#endif\n\n	/* GeorgeKuo: TODO skip checking in IBSS mode */\n	if (!netif_carrier_ok(prNetDev))\n		return -ENOTCONN;\n\n	rStatus = kalIoctl(prGlueInfo, wlanoidQueryFrequency,"],
["	rStatus = kalIoctl(prGlueInfo, wlanoidQueryInfrastructureMode, &eOpMode,","#ifdef CFG_SUPPORT_SNIFFER_RADIOTAP\n	/* airodump-ng asks here and gives up if it is not monitor mode */\n	if (prNetDev->ieee80211_ptr && prNetDev->ieee80211_ptr->iftype ==\n		NL80211_IFTYPE_MONITOR) {\n		*pu4Mode = IW_MODE_MONITOR;\n		return 0;\n	}\n#endif\n\n	rStatus = kalIoctl(prGlueInfo, wlanoidQueryInfrastructureMode, &eOpMode,"]]);
