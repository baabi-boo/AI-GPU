// SPDX-License-Identifier: Apache-2.0

// Passive one-job observation of the existing P161 public authorization.
// This module cannot drive the P161 READY path or authorize a media access.
// It exports a qualified witness only while the original real grant is live.
module VX_dxa_v2_p161_write_authority_witness #(
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter logic [7:0] P161_AUTH_TAG = 8'h9d
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire p161_auth_fire,
    input  wire [31:0] p161_auth_epoch,
    input  wire [63:0] p161_auth_base,
    input  wire [63:0] p161_auth_end,
    input  wire p161_auth_report_fire,
    input  wire [31:0] p161_auth_report_epoch,
    input  wire [7:0] p161_auth_report_tag,
    input  wire [1:0] p161_auth_report_status,
    input  wire p161_auth_report_cfg_paid,
    input  wire [1:0] p161_auth_report_cfg_status,
    input  wire p161_grant_live,
    output wire witnessed_grant_live,
    output wire [31:0] witnessed_grant_epoch,
    output wire [63:0] witnessed_grant_base,
    output wire [63:0] witnessed_grant_end,
    output wire protocol_fault
);
    wire unused_close_seen;
    VX_dxa_v2_p161_write_authority_witness_core #(.HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .P161_AUTH_TAG(P161_AUTH_TAG)) core (
        .clk, .reset, .independent_fault, .p161_auth_fire,
        .p161_auth_epoch, .p161_auth_base, .p161_auth_end, .p161_auth_report_fire,
        .p161_auth_report_epoch, .p161_auth_report_tag, .p161_auth_report_status, .p161_auth_report_cfg_paid,
        .p161_auth_report_cfg_status, .p161_grant_live, .witnessed_grant_live, .witnessed_grant_epoch,
        .witnessed_grant_base, .witnessed_grant_end, .protocol_fault, .actual_close_cfg_pay(1'b0),
        .actual_close_epoch(32'b0), .actual_close_base(64'b0), .actual_close_end(64'b0), .write_close_seen(unused_close_seen)
    );
endmodule
