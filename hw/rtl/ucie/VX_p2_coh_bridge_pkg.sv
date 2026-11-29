// SPDX-License-Identifier: Apache-2.0
`ifndef VX_P2_COH_BRIDGE_PKG_SV
`define VX_P2_COH_BRIDGE_PKG_SV

package VX_p2_coh_bridge_pkg;

    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;

    // -------------------------------------------------------------------------
    // Unified Pillar 2 Integration Bridge Constants & Types
    // -------------------------------------------------------------------------
    localparam int P2_DEFAULT_MESH_X = 2;
    localparam int P2_DEFAULT_MESH_Y = 2;
    localparam int P2_DEFAULT_SLICES = 4;
    localparam int P2_ARCH_SLICES    = 8;
    localparam int P2_MAX_SLICES     = 8;
    localparam int P2_MEM_DATA_W     = L2_SECTOR_BITS; // 512b backing memory beat

    typedef enum logic [1:0] {
        P2_MSG_REQ = 2'd0,
        P2_MSG_SNP = 2'd1,
        P2_MSG_RSP = 2'd2,
        P2_MSG_DAT = 2'd3
    } p2_msg_class_e;

    typedef struct packed {
        logic                      valid;
        logic                      is_write;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_PA_W-1:0]        addr;
        logic [P2_MEM_DATA_W-1:0]  wdata;
        logic [63:0]               wstrb;
        logic [2:0]                mig_part_id;
        logic                      poison;
    } p2_backing_mem_req_t;

    typedef struct packed {
        logic                      valid;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_PA_W-1:0]        addr;
        logic [P2_MEM_DATA_W-1:0]  rdata;
        logic                      err;
        logic                      poison;
    } p2_backing_mem_rsp_t;

    typedef struct packed {
        noc_perf_cnt_t             noc;
        l2_perf_cnt_t              l2;
        ucie_perf_cnt_t            ucie;
        logic [31:0]               d2d_coherent_hops;
        logic [31:0]               local_slice_hits;
        logic [31:0]               remote_die_fwds;
    } p2_system_telemetry_t;

    function automatic noc_vn_e p2_msg_class_to_vn(
        input p2_msg_class_e mclass
    );
        case (mclass)
            P2_MSG_REQ: return VN_REQ;
            P2_MSG_SNP: return VN_SNP;
            P2_MSG_RSP: return VN_RSP;
            P2_MSG_DAT: return VN_DAT;
            default:    return VN_REQ;
        endcase
    endfunction

    function automatic ucie_slot_type_e p2_vn_to_ucie_slot(
        input noc_vn_e vn
    );
        case (vn)
            VN_REQ:  return UCIE_SLOT_COH_REQ;
            VN_SNP:  return UCIE_SLOT_COH_SNP;
            VN_RSP:  return UCIE_SLOT_COH_RSP;
            VN_DAT:  return UCIE_SLOT_COH_DAT;
            default: return UCIE_SLOT_COH_RSP;
        endcase
    endfunction

    function automatic noc_vn_e p2_ucie_slot_to_vn(
        input ucie_slot_type_e stype
    );
        case (stype)
            UCIE_SLOT_COH_REQ: return VN_REQ;
            UCIE_SLOT_COH_SNP: return VN_SNP;
            UCIE_SLOT_COH_RSP: return VN_RSP;
            UCIE_SLOT_COH_DAT: return VN_DAT;
            default:           return VN_RSP;
        endcase
    endfunction

    function automatic noc_coord_t p2_slice_to_coord(
        input logic [L2_SLICE_ID_W-1:0] slice_id,
        input int                       mesh_x
    );
        logic [NOC_NODE_ID_W-1:0] nid;
        nid = {{(NOC_NODE_ID_W-L2_SLICE_ID_W){1'b0}}, slice_id};
        return noc_node_id_to_coord(nid, mesh_x);
    endfunction

    function automatic logic p2_bridge_params_valid();
        return (P2_DEFAULT_MESH_X == 2) &&
               (P2_DEFAULT_MESH_Y == 2) &&
               (P2_DEFAULT_SLICES == 4) &&
               (P2_ARCH_SLICES == 8) &&
               (P2_MAX_SLICES == 8) &&
               (P2_MEM_DATA_W == 512);
    endfunction

endpackage

`endif // VX_P2_COH_BRIDGE_PKG_SV
